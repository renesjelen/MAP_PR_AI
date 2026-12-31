"""Developer tests only; no acceptance fixtures or model calls."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.structured_report import structured_report, wire
from projectmap.release import scoped_graph

FILES = {
    "dispatch.py": "from logic.relay import relay as deliver\ndef run():\n    return deliver()\ndef dynamic(receiver):\n    return receiver.deliver()\n",
    "logic/relay.py": "from .worker import send as relay\n",
    "logic/worker.py": "def send():\n    return 17\n",
}
SITE = "dispatch.py:3:deliver"
DYNAMIC = "dispatch.py:5:receiver.deliver"
PACKAGE = Path(__file__).resolve().parents[1]


def fixture(root):
    for name, content in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf8")
    index = root / ".projectmap/out/graph.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps(build_graph(root, history_limit=0)), encoding="utf8")
    return Graph(root, index)


def report(g, **args):
    return json.loads(structured_report(g, {"sites": [SITE], **args}))


def cli(g, tool, args):
    return subprocess.run([sys.executable, "-B", "-X", "utf8", str(PACKAGE/"map.py"),
                           "call", tool, "--root", str(g.root), "--args", json.dumps(args)],
                          cwd=PACKAGE, capture_output=True, encoding="utf8", timeout=120)


def test_exact_report_binding(tmp_path):
    g = fixture(tmp_path)
    row = report(g)
    assert row["status"] == "verified"
    assert row["report_digest"] == hashlib.sha256(wire(row["report"]).encode("utf8")).hexdigest()
    claim, = row["report"]["claims"]
    assert claim["claim_id"] and claim["evidence_id"]
    transitions = claim["transitions"]
    assert [(s["role"],s["path"],s["lines"]) for s in transitions] == [
        ("from", "dispatch.py",[3,3]), ("via","dispatch.py",[1,1]),
        ("via","logic/relay.py",[1,1]), ("to","logic/worker.py",[1,2])]
    assert len({s["transition_id"] for s in transitions}) == 4
    assert row["cost"] == {"claim_builds":1,"claim_verify_calls":1,"report_checks":1,
                           "checked_utf8_bytes":len(wire(row["report"]).encode("utf8")),
                           "repair_attempts":0,"model_calls":0}
    assert row == report(g)


@pytest.mark.parametrize("change,reason", [
    ("missing_hop","missing_transition"),("reorder","transition_order_mismatch"),
    ("foreign_path","transition_evidence_mismatch"),("line","transition_evidence_mismatch"),
    ("evidence","claim_metadata_mismatch"),("remove_claim","missing_claim"),
    ("duplicate","unexpected_or_duplicate_transition"),("snapshot","snapshot_mismatch")])
def test_report_rejections_identify_minimal_action(tmp_path, change, reason):
    g = fixture(tmp_path)
    draft = copy.deepcopy(report(g)["report"])
    row = draft["claims"][0]
    steps = row["transitions"]
    missing_id = steps[2]["transition_id"]
    if change == "missing_hop":
        steps.pop(2)
    elif change == "reorder":
        steps[1],steps[2] = steps[2],steps[1]
    elif change == "foreign_path":
        steps[2]["path"] = "alien.py"
    elif change == "line":
        steps[2]["lines"] = [19,19]
    elif change == "evidence":
        row["evidence_id"] = "0"*64
    elif change == "remove_claim":
        draft["claims"].clear()
    elif change == "duplicate":
        steps.append(copy.deepcopy(steps[0]))
    else:
        draft["graph_revision"] = "0"*64
    with pytest.raises(ValueError) as err:
        report(g,draft=wire(draft),repair=False)
    failure = json.loads(str(err.value))
    assert failure["status"] == "rejected" and failure["report"] is None
    assert all(x["id"] and x["minimal_action"] for x in failure["diagnostics"])
    assert reason in {x["reason"] for x in failure["diagnostics"]}
    if change == "missing_hop":
        assert missing_id in {x["id"] for x in failure["diagnostics"]}
    assert failure["cost"]["repair_attempts"] == 0


def test_one_repair_accounted_and_bound(tmp_path):
    g = fixture(tmp_path)
    original = report(g)
    draft = copy.deepcopy(original["report"])
    draft["claims"][0]["transitions"].pop(2)
    raw = wire(draft)
    repaired = report(g,draft=raw)
    assert repaired["status"] == "verified"
    assert repaired["report"] == original["report"]
    assert repaired["report_digest"] == original["report_digest"]
    assert repaired["cost"]["report_checks"] == 2 and repaired["cost"]["repair_attempts"] == 1
    assert repaired["cost"]["checked_utf8_bytes"] == len(raw.encode("utf8"))+len(wire(original["report"]).encode("utf8"))
    assert repaired["attempts"][0]["issues"] and not repaired["attempts"][1]["issues"]
    assert repaired["attempts"][1]["input_digest"] == repaired["report_digest"]


def test_uncertainty_is_not_success_after_repair(tmp_path):
    g = fixture(tmp_path)
    with pytest.raises(ValueError) as err:
        report(g,sites=[SITE,DYNAMIC],draft="{}",repair=True)
    failure = json.loads(str(err.value))
    assert failure["status"] == "rejected"
    assert failure["cost"]["repair_attempts"] == 1
    assert failure["cost"]["report_checks"] == 2
    warning = report(g,sites=[SITE,DYNAMIC],mode="navigate")
    assert warning["status"] == "warning"
    a,b = warning["report"]["claims"]
    assert a["status"] == "verified"
    assert b["status"] == "uncertain" and b["transitions"] == []
    assert warning["diagnostics"][0]["id"] == b["claim_id"]


def test_stale_source_never_emitted(tmp_path):
    g = fixture(tmp_path)
    before = report(g)
    (tmp_path/"logic/relay.py").write_text("# changed source\n",encoding="utf8")
    with pytest.raises(ValueError) as err:
        report(g,draft=wire(before["report"]))
    assert json.loads(str(err.value))["report"] is None
    warning = report(g,mode="navigate")
    assert warning["status"] == "warning" and warning["report"] is None


def test_scope_does_not_expose_hidden_route(tmp_path):
    g = fixture(tmp_path)
    limited = scoped_graph(g, {"pins":set(FILES)-{"logic/relay.py"}})
    warning = report(limited,mode="navigate")
    assert warning["status"] == "warning"
    assert "logic/relay.py" not in wire(warning)
    with pytest.raises(ValueError):
        report(limited)


def test_cli_mcp_same_exact_report_and_error(tmp_path):
    g = fixture(tmp_path)
    ok = cli(g,"structured_report",{"sites":[SITE]})
    assert ok.returncode == 0,ok.stderr
    result = json.loads(ok.stdout)
    assert result == report(g)
    bad = cli(g,"structured_report",{"sites":[DYNAMIC]})
    assert bad.returncode != 0 and not bad.stdout and "rejected" in bad.stderr
    nav = cli(g,"structured_report",{"sites":[DYNAMIC],"mode":"navigate"})
    assert nav.returncode == 0 and json.loads(nav.stdout)["status"] == "warning"
    historical = cli(g,"trace_flow",{"query":"dispatch.py::run","target":"logic/worker.py::send"})
    assert historical.returncode == 0 and "logic/worker.py" in historical.stdout
    messages = [
        {"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"dev-test","version":"1"}}},
        {"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}},
        {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"structured_report","arguments":{"sites":[SITE]}}},
        {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"structured_report","arguments":{"sites":[DYNAMIC]}}},
        {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"structured_report","arguments":{"sites":[DYNAMIC],"mode":"navigate"}}},
    ]
    process = subprocess.run([sys.executable,"-B","-X","utf8",str(PACKAGE/"map.py"),"mcp","--root",str(g.root)],
                             input="\n".join(map(json.dumps,messages))+"\n",capture_output=True,encoding="utf8",cwd=PACKAGE,timeout=120)
    assert process.returncode == 0,process.stderr
    responses = {r["id"]:r for r in map(json.loads,process.stdout.splitlines())}
    assert any(t["name"]=="structured_report" for t in responses[2]["result"]["tools"])
    assert not responses[3]["result"]["isError"]
    assert json.loads(responses[3]["result"]["content"][0]["text"]) == result
    assert responses[4]["result"]["isError"] and "rejected" in responses[4]["result"]["content"][0]["text"]
    assert not responses[5]["result"]["isError"]
    assert json.loads(responses[5]["result"]["content"][0]["text"])["status"] == "warning"




def test_repair_stops_on_second_failed_check(tmp_path, monkeypatch):
    from projectmap import structured_report as module
    g = fixture(tmp_path)
    attempts = []
    def always_reject(expected, candidate):
        attempts.append(candidate)
        return [module.issue("report","injected_check_failure","Do not publish.")]
    monkeypatch.setattr(module,"_compare",always_reject)
    with pytest.raises(ValueError) as err:
        report(g,draft="{}",repair=True)
    failure = json.loads(str(err.value))
    assert len(attempts) == 2 and failure["cost"]["report_checks"] == 2
    assert failure["cost"]["repair_attempts"] == 1 and failure["report"] is None

