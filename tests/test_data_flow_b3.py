"""Open developer fixtures: no project code or DB is executed."""
from pathlib import Path
import json
import pytest
from projectmap.freshness import update
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch
from projectmap.task_tools import digest

API="""from fastapi import FastAPI
from service import store
app = FastAPI()
@app.post("/orders")
def submit(payload, other, db):
    if payload.amount > 0:
        value = payload.amount * 2
        store(db, value)
        db.execute("INSERT INTO audit VALUES (?)", (other.amount,))
        db.execute("INSERT INTO guard_log VALUES (?)", (1,))
    else:
        db.execute("INSERT INTO declined VALUES (?)", (other.amount,))
    return 1
"""
SERVICE="""def store(db, value):
    actual = value + 1
    db.execute("INSERT INTO orders VALUES (?)", (actual,))
    db.commit()
"""
def setup(root,api=API,service=SERVICE):
    for p,s in {"main.py":api,"service.py":service,
        ".projectmap/config.yaml":'knowledge: {enabled: false}\nignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n'}.items():
        f=root/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(s,encoding="utf8")
    assert update(root)==0
    return Graph(root,root/".projectmap/out/graph.json")
def read(g,**extra):
    return json.loads(dispatch("process_map",g,dict({"query":"POST /orders","mode":"dataflow","field":"payload.amount","limit":100},**extra)))
def effects(result):
    return {r.get("resource"):r for r in result["items"] if r["kind"]=="effect"}

def test_selected_field_and_arguments(tmp_path):
    g=setup(tmp_path);result=read(g);rows=effects(result)
    assert not result["partial"] and not result["runtime_verified"] and not result["tests_executed"]
    assert rows["orders"]["relation"]=="data_and_control"
    assert rows["orders"]["path"]=="service.py" and rows["orders"]["line"]==3
    assert {s["kind"] for s in rows["orders"]["data_steps"]}>={"input_field","value_transform","argument_binding","callee_parameter","write_argument"}
    assert rows["orders"]["guards"][0]["branch"] is True
    ids=set()
    for step in rows["orders"]["data_steps"]:
        assert all(parent in ids for parent in step["parents"])
        ids.add(step["id"])
        text=(tmp_path/step["path"]).read_text(encoding="utf8")
        assert step["file_text_digest"]==digest(text)
    for k in ("audit","guard_log","declined"):
        assert not rows[k]["data_steps"] and rows[k]["relation"]=="control_only"
    assert rows["declined"]["guards"][0]["branch"] is False
    assert not rows[None]["data_steps"] # commit is not a value transfer

def test_other_same_named_field(tmp_path):
    g=setup(tmp_path);r=effects(read(g,field="other.amount"))
    assert r["audit"]["relation"]=="data" and r["declined"]["relation"]=="data"
    assert r["orders"]["relation"]=="no_selected_input_dependency"

def test_no_false_control_after_join(tmp_path):
    api=API.replace("    return 1\n","    db.execute('INSERT INTO after_join VALUES (?)', (1,))\n    return 1\n")
    g=setup(tmp_path,api);r=effects(read(g))
    assert r["after_join"]["guards"]==[] and r["after_join"]["relation"]=="no_selected_input_dependency"

def test_implicit_selection_stops_at_join(tmp_path):
    api=API.replace("        value = payload.amount * 2\n","        value = 2\n").replace("    else:\n","    else:\n        value = 3\n").replace("    return 1\n","    db.execute('INSERT INTO after_join VALUES (?)', (value,))\n")
    g=setup(tmp_path,api);r=read(g)
    assert r["partial"] and "after_join" not in effects(r)
    assert any(x.get("reason")=="branch_join_implicit_value_selection" for x in r["items"])

def test_unknown_does_not_inherit_effect(tmp_path):
    api=API.replace("store(db, value)","getattr(unknown, 'store')(db, value)")
    g=setup(tmp_path,api);r=read(g)
    assert r["partial"] and "orders" not in effects(r)
    assert any(x.get("reason")=="dynamic_call_target" for x in r["items"])

def test_guard_early_exit_control(tmp_path):
    api=API[:API.index("    if payload.amount")] + """    if payload.amount < 0:
        return 0
    db.execute("INSERT INTO accepted VALUES (?)", (1,))
"""
    g=setup(tmp_path,api);r=effects(read(g))
    assert r["accepted"]["relation"]=="control_only" and r["accepted"]["guards"][0]["branch"] is False

def test_stale_and_invalid_field(tmp_path):
    g=setup(tmp_path)
    with pytest.raises(ValueError):read(g,field="missing.amount")
    (tmp_path/"service.py").write_text(SERVICE.replace("+ 1","+ 2"),encoding="utf8")
    with pytest.raises(ValueError):read(g)

def test_unknown_alias_does_not_upgrade(tmp_path):
    api=API.replace("value = payload.amount * 2","value = unknown(payload.amount)")
    g=setup(tmp_path,api);r=read(g)
    assert r["partial"] and "orders" not in effects(r)
    assert any(x.get("reason")=="unproven_call_target" for x in r["items"])

def test_pagination_and_bounded_compact(tmp_path):
    g=setup(tmp_path)
    r=read(g,limit=1);assert r["next_offset"]==1
    assert read(g,limit=1,offset=1)["items"]!=r["items"]
    r=read(g,max_tokens=4096)
    assert not r["state"]["runtime_verified"]
    assert "evidence" in r["sections"] or r["partial"]

def test_impact_stale_confidence_and_cycle_bounds(tmp_path,monkeypatch):
    from projectmap.mcp_server import tool_impact
    from projectmap import impact_witnesses as iw
    from types import SimpleNamespace
    g=setup(tmp_path)
    query={"mode":"witnesses","query":"service.py::store","max_tokens":8192}
    (tmp_path/"main.py").write_text(API.replace("* 2","* 3"),encoding="utf8")
    row=json.loads(tool_impact(g,query))
    assert any(v["confidence"]=="stale_or_unverified" for v in row["items"])
    assert all(v["current_binding_verified"] is False for v in row["items"])
    nodes={str(i):{"id":str(i),"kind":"symbol","path":str(i)+".py","label":str(i)} for i in range(100)}
    edges=[{"from":str(i),"to":"0","rel":"calls","how":"local"} for i in range(1,100)]
    edges += [{"from":"0","to":"1","rel":"calls","how":"local"}]
    graph=SimpleNamespace(nodes=nodes,inc={key:[e for e in edges if e["to"]==key] for key in nodes})
    monkeypatch.setattr(iw,"MAX_VISITED",10)
    rows,bounds=iw.walk(graph,nodes["0"],8)
    assert bounds["visit_limit"] and len(rows)==9
    monkeypatch.setattr(iw,"MAX_EXAMINED",5)
    rows,bounds=iw.walk(graph,nodes["0"],8)
    assert bounds["edge_limit"] and not rows

def test_regression_call_reference_is_inferred_not_execution():
    from projectmap.regression import walk
    data={"nodes":[{"id":"f:a","kind":"file","path":"a.py"},{"id":"f:b","kind":"file","path":"b.py"}],
          "edges":[{"from":"f:b","to":"f:a","rel":"calls_ref","how":"local"}]}
    reach,_,_=walk(data,{"a.py","b.py"},{"a.py"},4)
    assert reach["b.py"]["inferred"] is True

def test_container_alias_has_proof_and_rebinding_does_not_flow(tmp_path):
    api=API.replace("    if payload.amount > 0:","    alias = payload\n    if alias.amount > 0:").replace("value = payload.amount * 2","value = alias.amount * 2")
    g=setup(tmp_path,api);r=effects(read(g))
    assert any(step["kind"]=="container_alias" and step["variable"]=="alias" for step in r["orders"]["data_steps"])
    other=tmp_path/"rebind"; other.mkdir()
    api=api.replace("alias = payload","alias = other")
    g=setup(other,api);r=effects(read(g))
    assert r["orders"]["relation"]=="no_selected_input_dependency"
