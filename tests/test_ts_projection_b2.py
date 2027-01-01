"""Source derived TS projection; developer controls, not independent RC cases."""
import json
from pathlib import Path

import pytest

from projectmap import grammars
from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.scip_wire import Index
from projectmap.ts_links import decode

F = {
    "a.ts": 'export function save() { return 1; }\n',
    "b.ts": 'export function save() { return 2; }\n',
    "facade.ts": 'export { save as persist } from "./a";\n',
    "use.ts": 'import { persist as run } from "./facade";\nexport function execute() { return run(); }\nconst note = "run"; // run\n',
    "missing.ts": 'import { save } from "./b";\nexport function execute() { return save(); }\n',
}
def fixture(tmp_path, monkeypatch, files=None):
    assets=Path(__file__).resolve().parents[1]/"assets"/"grammars"
    if assets.is_dir(): monkeypatch.setenv("PROJECTMAP_GRAMMARS",str(assets))
    try:
        if "typescript" not in grammars.downloaded(tmp_path): pytest.skip("local TS grammar not installed")
    except grammars.GrammarUnavailable: pytest.skip("local TS grammar not installed")
    files=F if files is None else files
    for p,t in files.items():
        dest=tmp_path/p;dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(t,encoding="utf8")
    graph=tmp_path/".projectmap/out/graph.json"
    graph.parent.mkdir(parents=True,exist_ok=True)
    graph.write_text(json.dumps(build_graph(tmp_path,history_limit=0),ensure_ascii=False),encoding="utf8")
    idx=Index(); idx.metadata.project_root=tmp_path.as_uri()
    idx.metadata.tool_info.name="fixture";idx.metadata.tool_info.version="1"
    return Graph(tmp_path,graph),idx,files
def doc(index,files,path,rows):
    d=index.documents.add(relative_path=path,text=files[path],position_encoding=2)
    for row,start,end,identity,role in rows:
        d.occurrences.add(symbol=identity,range=[row,start,end],symbol_roles=role)
    return d
def defs(index,files):
    doc(index,files,"a.ts",[(0,16,20,"a/save",1)])
    doc(index,files,"b.ts",[(0,16,20,"b/save",1)])
def main(tmp_path,monkeypatch):
    g,index,files=fixture(tmp_path,monkeypatch)
    defs(index,files)
    doc(index,files,"use.ts",[(1,35,38,"a/save",0),(2,14,17,"a/save",0),(2,23,26,"a/save",0)])
    return g,index
def test_projection_and_partial_index(tmp_path,monkeypatch):
    g,index=main(tmp_path,monkeypatch)
    result=decode(g,index)
    assert result["ignored_invalid_sites"]==2
    assert result["proves_execution"] is False
    rows=result["references"]
    assert {(r["path"],r["target"],r["basis"]) for r in rows}=={
        ("use.ts","sym:a.ts::save","scip_and_local_source"),("missing.ts","sym:b.ts::save","local_source_only")}
    assert all(r["relation"]=="reference_advisory" for r in rows)
    for row in rows:
        assert row["reference_id"] in result["incoming_ids"][row["target"]]
        assert row["reference_id"] in result["outgoing_ids"][row["path"]]
    assert decode(g,index)==result

def test_conflicting_index_does_not_override_source(tmp_path,monkeypatch):
    g,index=main(tmp_path,monkeypatch)
    index.documents[-1].occurrences[0].symbol="b/save"
    result=decode(g,index)
    assert not any(r["path"]=="use.ts" for r in result["references"])
    assert result["conflicts"]==[{"path":"use.ts","codepoint_range":[1,35,38],
        "status":"conflict","declared_target":"sym:b.ts::save","local_target":"sym:a.ts::save"}]

def test_shadowing_and_name_only_do_not_become_local_source(tmp_path,monkeypatch):
    files=dict(F,**{"shadow.ts":'import { save } from "./a";\nfunction execute(save: ()=>void) { save(); }\n',
                  "bare.ts":'function execute() { save(); }\n'})
    g,index,files=fixture(tmp_path,monkeypatch,files)
    defs(index,files)
    rows=decode(g,index)["references"]
    assert not any(r["path"] in ("shadow.ts","bare.ts") for r in rows)
    assert {r["path"] for r in rows}=={"use.ts","missing.ts"}

def test_ambiguous_path_and_removed_reexport(tmp_path,monkeypatch):
    files=dict(F,**{"a/index.ts":F["a.ts"]})
    g,index,files=fixture(tmp_path,monkeypatch,files)
    defs(index,files)
    rows=decode(g,index)["references"]
    assert not any(r["path"]=="use.ts" for r in rows)
    (tmp_path/"a/index.ts").write_text("changed",encoding="utf8")
    # New open snapshot; only renamed export, not the old symbol, is eligible.
    other=tmp_path/"second"; other.mkdir()
    files=dict(F);files["facade.ts"]='export { save as newName } from "./a";\n'
    g,index,files=fixture(other,monkeypatch,files)
    defs(index,files)
    assert not any(r["path"]=="use.ts" for r in decode(g,index)["references"])

def test_utf16_and_stable_id_across_index_presence(tmp_path,monkeypatch):
    files=dict(F);files["use.ts"]='import { persist as run } from "./facade";\nexport function execute() { const note="🦊"; return run(); }\n'
    g,index,files=fixture(tmp_path,monkeypatch,files)
    defs(index,files)
    local=next(r for r in decode(g,index)["references"] if r["path"]=="use.ts")
    line=files["use.ts"].splitlines()[1];at=len(line[:line.index("run")].encode("utf-16-le"))//2
    doc(index,files,"use.ts",[(1,at,at+3,"a/save",0)])
    both=next(r for r in decode(g,index)["references"] if r["path"]=="use.ts")
    assert both["reference_id"]==local["reference_id"] and both["basis"]=="scip_and_local_source"
    assert both["start"]==local["start"]+1
