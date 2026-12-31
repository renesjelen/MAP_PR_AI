"""Generic semantic safety tests. Synthetic SCIP declarations are not executable code."""
import json
from types import SimpleNamespace
import pytest
from projectmap import scip
from projectmap.python_calls import call_occurrences
from projectmap.task_tools import get_symbol_source
from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.scip_wire import Index
from projectmap.budget import counter
from projectmap.explore import graph_revision

FILES = {
    "provider.py": "def perform():\n    return 'value'\n\nclass Router:\n    def move(self): return 1\n",
    "alternate.py": "from provider import Router\nclass Child(Router):\n    def move(self): return 2\n",
    "bridge.py": "from provider import perform as exported\n",
    "consumer.py": (
        "from bridge import exported as launch\n"
        "def go():\n    note = 'ч🌿'; return launch(), launch()\n"
        "def conditional(flag):\n    if flag:\n        from provider import perform as picked\n    return picked()\n"
        "def write():\n    from provider import perform as picked\n    picked = lambda: None\n    return picked()\n"
        "def remove():\n    from provider import perform as picked\n    del picked\n    return picked()\n"
        "def dispatch(router):\n    return router.move()\n"
        "def reference():\n    return launch\n"
        "def cyclic():\n    from cycle_a import forged\n    return forged()\n"
    ),
    "cycle_a.py": "from cycle_b import forged\n",
    "cycle_b.py": "from cycle_a import forged\n",
}
def emit(doc, token, span, role=0):
    q=doc.occurrences.add(symbol=token,symbol_roles=role)
    q.range.extend(span)
def graph_case(tmp):
    idx=Index()
    idx.metadata.project_root=tmp.as_uri()
    idx.metadata.tool_info.name="fixture"
    idx.metadata.tool_info.version="1"
    for path,text in FILES.items():
        (tmp/path).write_text(text,encoding="utf8")
        d=idx.documents.add(relative_path=path,text=text,position_encoding=2)
        if path=="provider.py":
            emit(d,"perform",[0,4,11],1)
            emit(d,"declared_move",[4,8,12],1)
        if path=="alternate.py":
            emit(d,"child_move",[2,8,12],1)
            d.symbols.add(symbol="child_move").relationships.add(symbol="declared_move",is_implementation=True)
        if path=="consumer.py":
            for line,spelling,identity in [(3,"launch","perform"),(7,"picked","perform"),(11,"picked","perform"),(15,"picked","perform"),(17,"router.move","declared_move")]:
                for item in call_occurrences(text,line,spelling):
                    emit(d,identity,item["utf16"],8)
    path=tmp/".projectmap/out/graph.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(build_graph(tmp,history_limit=0)),encoding="utf8")
    return Graph(tmp,path),idx
def attach(g,idx):
    p=g.root/".projectmap/out/input.scip"
    p.write_bytes(idx.SerializeToString())
    return scip.command(g.root,SimpleNamespace(attach=p,detach=False,snapshot=False,status=False))
def call(g,line,query,**args):
    return json.loads(get_symbol_source(g,dict(at=f"consumer.py:{line}",query=query,max_tokens=4096,with_revision=True,**args)))
def test_same_line_and_lexical_refusals(tmp_path):
    g,index=graph_case(tmp_path);attach(g,index)
    sites=call_occurrences(FILES["consumer.py"],3,"launch")
    assert len(sites)==2 and sites[0]["utf16"]!=sites[1]["utf16"]
    with pytest.raises(ValueError):call(g,3,"launch")
    for site in sites:
        row=call(g,3,"launch",at_utf16=site["utf16"])
        assert row["view"]=="source" and row["path"]=="provider.py"
        assert row["call_site"]["utf16"]==site["utf16"] and row["scip"]["status"]=="confirmed"
    for line in (7,11,15):
        row=call(g,line,"picked")
        assert row["view"]=="advisory" and row["status"]=="unproven" and "path" not in row
        assert row["declaration_basis"]=="declaration_only"
        assert json.loads(get_symbol_source(g,dict(row["declaration_request"],max_tokens=4096)))["path"]=="provider.py"
    with pytest.raises(ValueError):call(g,17,"router.move")
    with pytest.raises(ValueError):call(g,19,"launch")
    with pytest.raises(ValueError):call(g,22,"forged")
def test_budget_continuation_and_stale(tmp_path,monkeypatch):
    monkeypatch.delenv("TIKTOKEN_CACHE_DIR",raising=False)
    counter.cache_clear()
    g,index=graph_case(tmp_path);first=attach(g,index)
    site=call_occurrences(FILES["consumer.py"],3,"launch")[0]["utf16"]
    low=dict(at="consumer.py:3",at_utf16=site,query="launch",max_tokens=512)
    data=json.loads(get_symbol_source(g,low))
    assert counter(g.root)(json.dumps(data,ensure_ascii=False,separators=(",",":")))<=512
    assert data["view"] == "route" and data["status"]=="source_pending"
    if data["view"]=="route":
        assert "lines" not in data and data["reason"]=="source_budget"
        full=json.loads(get_symbol_source(g,dict(low,max_tokens=4096,with_revision=True,
            expected_revision=data["expected_revision"],expected_proof=data["expected_proof"])))
        assert full["view"]=="source" and full["path"]==data["path"]
    old=(tmp_path/"provider.py").read_bytes()
    (tmp_path/"provider.py").write_bytes(old+b"\n# changed\n")
    with pytest.raises(ValueError):call(g,3,"launch",at_utf16=site)
    (tmp_path/"provider.py").write_bytes(old)
    assert graph_revision(g,check_disk=True)
    index.metadata.project_root=tmp_path.parent.as_uri()
    with pytest.raises(ValueError):attach(g,index)
    assert scip._active(g)[0]["index"]==first["index"]
    (tmp_path/"provider.py").rename(tmp_path/"renamed.py")
    with pytest.raises(ValueError):call(g,3,"launch",at_utf16=site)
    (tmp_path/"renamed.py").rename(tmp_path/"provider.py")
    (tmp_path/"provider.py").unlink()
    with pytest.raises(ValueError):call(g,3,"launch",at_utf16=site)
