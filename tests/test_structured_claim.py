"""Developer-designed tests; independent acceptance intentionally not included."""
import copy
import hashlib
import json

import pytest

from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.structured_claim import build_claim, verify_claim

FILES = {
    "consumer.py": "from gateway import submit as dispatch\ndef execute():\n    return dispatch()\n",
    "gateway/__init__.py": "from .bridge import transmit as submit\n",
    "gateway/bridge.py": "from .engine import write as transmit\n",
    "gateway/engine.py": "def write():\n    return 17\n",
    "other.py": "def write():\n    return 99\n",
}


def graph_at(root, files=None):
    for name, text in (FILES if files is None else files).items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf8")
    index = root / ".projectmap" / "out" / "graph.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps(build_graph(root, history_limit=0)), encoding="utf8")
    return Graph(root, index)


def claim(g):
    return build_claim(g, "consumer.py", 3, "dispatch")


def test_ordered_alias_chain_and_digests(tmp_path):
    g = graph_at(tmp_path)
    row = claim(g)
    assert row["status"] == "verified"
    assert row["from"]["symbol_id"] == "sym:consumer.py::execute"
    assert [hop["path"] for hop in row["via"]] == ["consumer.py", "gateway/__init__.py", "gateway/bridge.py"]
    assert row["to"]["symbol_id"] == "sym:gateway/engine.py::write"
    for witness in [row["from"], *row["via"], row["to"]]:
        file = g.root / witness["path"]
        start, end = witness["lines"]
        assert witness["text"] == "\n".join(file.read_text(encoding="utf8").split("\n")[start-1:end])
        assert witness["text_digest"] == hashlib.sha256(witness["text"].encode("utf8")).hexdigest()
        assert witness["file_input_digest"] == hashlib.sha256(file.read_bytes()).hexdigest()
    assert row["input_digest"] != row["graph_revision"] != row["evidence_id"]
    assert row == claim(g) == verify_claim(g, row)


@pytest.mark.parametrize("change", ["reorder", "remove", "foreign", "range", "text", "terminal", "owner", "status", "id"])
def test_claim_tampering(tmp_path, change):
    g = graph_at(tmp_path)
    forged = copy.deepcopy(claim(g))
    if change == "reorder":
        forged["via"].reverse()
    elif change == "remove":
        forged["via"].pop()
    elif change == "foreign":
        forged["via"][1]["path"] = "other.py"
    elif change == "range":
        forged["via"][1]["lines"] = [2, 2]
    elif change == "text":
        forged["via"][1]["text"] = "from .engine import entirely_different"
    elif change == "terminal":
        forged["to"]["symbol_id"] = "sym:other.py::write"
    elif change == "owner":
        forged["from"]["symbol_id"] = "sym:other.py::write"
    elif change == "status":
        forged["status"] = "uncertain"
    else:
        forged["evidence_id"] = "0"*64
    with pytest.raises(ValueError):
        verify_claim(g, forged)


@pytest.mark.parametrize("change", ["change", "remove", "add"])
def test_stale_snapshot(tmp_path, change):
    g = graph_at(tmp_path)
    row = claim(g)
    if change == "remove":
        (tmp_path / "gateway/bridge.py").unlink()
    elif change == "change":
        (tmp_path / "gateway/bridge.py").write_text("from .engine import different as transmit\n", encoding="utf8")
    else:
        (tmp_path / "gateway.py").write_text("def submit(): pass\n", encoding="utf8")
    with pytest.raises(ValueError):
        verify_claim(g, row)


def test_foreign_snapshot_same_bytes(tmp_path):
    one = graph_at(tmp_path / "first")
    two = graph_at(tmp_path / "second")
    row = claim(one)
    assert row["input_digest"] == claim(two)["input_digest"]
    with pytest.raises(ValueError):
        verify_claim(two, row)


@pytest.mark.parametrize("change", ["reorder", "remove", "foreign", "multiple"])
def test_graph_route_disagrees_with_independent_source(tmp_path, change):
    g = graph_at(tmp_path)
    edge, = [e for e in g.out["sym:consumer.py::execute"] if e["rel"] == "calls"]
    if change == "reorder":
        edge["sites"][0][2].reverse()
    elif change == "remove":
        edge["sites"][0][2].pop()
    elif change == "foreign":
        edge["sites"][0][2][1] = ["other.py", 1]
    else:
        other = copy.deepcopy(edge)
        other["to"] = "sym:other.py::write"
        g.data["edges"].append(other)
        g.out[edge["from"]].append(other)
    row = claim(g)
    assert row["status"] == "uncertain"
    assert row["to"] is None and not row["via"]
    with pytest.raises(ValueError):
        verify_claim(g, row)


def test_scope_does_not_expose_hidden_hop(tmp_path):
    g = graph_at(tmp_path)
    limited = scoped_graph(g, {"pins": set(FILES) - {"gateway/bridge.py"}})
    row = claim(limited)
    assert row["status"] == "uncertain"
    assert "gateway/bridge.py" not in json.dumps(row)


def test_direct_proof_and_dynamic_refusal(tmp_path):
    g = graph_at(tmp_path, {"app.py": "def save(): pass\ndef run():\n    return save()\ndef unknown(receiver):\n    return receiver.save()\n"})
    direct = build_claim(g, "app.py", 3, "save")
    assert direct["status"] == "verified" and direct["via"] == []
    assert direct["to"]["symbol_id"] == "sym:app.py::save"
    assert verify_claim(g, direct) == direct
    uncertain = build_claim(g, "app.py", 5, "receiver.save")
    assert uncertain["status"] == "uncertain" and uncertain["to"] is None


def test_source_ambiguity_and_multiline_import(tmp_path):
    g = graph_at(tmp_path, {
        "entry.py": "from service import (\n    operation as act,\n)\ndef run():\n    return act()\ndef duplicate():\n    return act(), act()\n",
        "service.py": "def operation(): return 42\n",
    })
    row = build_claim(g, "entry.py", 5, "act")
    assert row["status"] == "verified" and row["via"][0]["lines"] == [1, 3]
    assert build_claim(g, "entry.py", 7, "act")["status"] == "uncertain"

