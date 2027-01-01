# Open developer capture: actual pytest subprocess, no external plugins.
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from projectmap import coverage_ledger as ledger
from projectmap.coverage_capture import normalize
from projectmap.freshness import update
from projectmap.mcp_server import Graph
from test_coverage_ledger import initialize,git,write


def test_actual_phase_capture_and_changed_line_priority(tmp_path,monkeypatch):
    root=tmp_path/"case";initialize(root)
    write(root,"mod.py",b"def choose(flag):\n    if flag:\n        return 10\n    return 20\n")
    write(root,"test_mod.py",b'''
import pytest
from mod import choose
@pytest.fixture
def cleanup():
    yield
    choose(False)
    raise RuntimeError("open fixture teardown")
def test_true():
    assert choose(True)==10
def test_false(cleanup):
    assert choose(False)==20
''')
    git(root,"add","--","mod.py","test_mod.py",".gitignore");git(root,"commit","-m","fixture")
    assert update(root)==0
    pins={p:ledger.sha((root/p).read_bytes()) for p in ("mod.py","test_mod.py")}
    manifest=tmp_path/"pins.json";manifest.write_bytes(ledger.packed({"source_files":pins}))
    raw=tmp_path/"raw.json";source=Path(__file__).resolve().parents[1]
    env=dict(os.environ,PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",PYTHONDONTWRITEBYTECODE="1",
             PYTHONPATH=os.pathsep.join([str(source),str(root),os.environ.get("PYTHONPATH","")]))
    pr=subprocess.run([sys.executable,"-B","-m","pytest","-q","-p","no:cacheprovider","-p","projectmap.pytest_capture",
        "--rootdir",str(root),"--projectmap-capture",str(raw),"--projectmap-pins",str(manifest),
        "--projectmap-run-id","developer-d1","test_mod.py"],cwd=root,env=env,capture_output=True,timeout=60)
    assert pr.returncode==1,(pr.stdout,pr.stderr)
    report=json.loads(raw.read_bytes());assert report["status"]=="COMPLETE"
    with pytest.raises(ValueError):normalize(root,raw,"0"*64,tmp_path/"bad")
    out=normalize(root,raw,ledger.sha(raw.read_bytes()),tmp_path/"normalized")
    g=Graph(root,root/".projectmap/out/graph.json")
    changed=json.loads(Path(out["artifact"]).read_bytes())
    changed["source_files"]["mod.py"]["line_count"]+=1
    bad=tmp_path/"bad-bounds.json";bad.write_bytes(ledger.packed(changed))
    with pytest.raises(ValueError,match="coordinate bounds"):ledger.import_run(g,bad,ledger.sha(bad.read_bytes()),out["manifest"])
    changed=json.loads(Path(out["artifact"]).read_bytes());changed["observations"][0]["phase_duration_ms"]+=1
    bad=tmp_path/"bad-phase.json";bad.write_bytes(ledger.packed(changed))
    with pytest.raises(ValueError,match="phase evidence"):ledger.import_run(g,bad,ledger.sha(bad.read_bytes()),out["manifest"])
    assert ledger.import_run(g,out["artifact"],out["sha256"],out["manifest"])["status"]=="IMPORTED"
    current=ledger.project(g)
    by={r["nodeid"].split("::")[-1]:r for r in current["test_results"]}
    assert by["test_true"]["current_outcome"]=="PASS" and by["test_false"]["current_outcome"]=="ERROR"
    assert by["test_false"]["phase_outcomes"]["teardown"]=="ERROR"
    assert by["test_false"]["phase_durations_ms"]["teardown"]>=0
    assert not by["test_false"]["capture_attested"]
    path=root/"mod.py";path.write_bytes(path.read_bytes().replace(b"return 10",b"return 11"))
    assert ledger.changed_capture_lines(root,"mod.py",report["capture_revision"],pins["mod.py"])=={3}
    assert ledger.changed_capture_lines(root,"mod.py",report["capture_revision"],"0"*64) is None
    suggestions=ledger.rerun_suggestions(g,["mod.py"])
    assert suggestions["items"][0]["nodeid"].endswith("test_true")
    assert suggestions["items"][0]["matched_changed_line"]
    assert {r["nodeid"].split("::")[-1] for r in suggestions["items"]}=={"test_true","test_false"}
    assert all(r["current_outcome"]=="UNKNOWN" for r in suggestions["items"])
    assert not suggestions["can_skip_tests"]
    # No historical code reads outside ordinary projection.
    from projectmap import coverage_ledger as module
    narrowed=type("G",(),{"root":root,"profile_paths":{"mod.py","test_mod.py"},"data":g.data,"nodes":g.nodes,"owner":g.owner})()
    def forbidden(*args):raise AssertionError("historical blob read outside ordinary projection")
    monkeypatch.setattr(module,"changed_capture_lines",forbidden)
    result=module.rerun_suggestions(narrowed,["mod.py"])
    assert all(not x["matched_changed_line"] for x in result["items"])
