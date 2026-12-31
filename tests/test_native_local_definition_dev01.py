"""Predeclared narrow local lexical proof; synthetic source, never executed."""
import ast,json
import pytest
from projectmap.python_calls import direct_local_definition,call_occurrences
from projectmap.config import DEFAULT_GRAPH
from projectmap.freshness import update,sha
from projectmap.mcp_server import Graph
from projectmap.portable import configure


def module(*lines):return chr(10).join([*lines,""])


GOOD=module("def tally(n):","    return n + 2","def total(n):","    return tally(n)")


def test_local_source_proof_shape():
    assert direct_local_definition(ast.parse(GOOD),4,"tally")=={
        "owner":"total","owner_span":[3,4],"target":"tally","target_span":[1,2]}


@pytest.mark.parametrize("text,line",[
    (module("def tally(n):","    return n + 2","def total(tally):","    return tally(1)"),4),
    (module("def tally(n):","    return n + 2","tally = lambda x: x","def total(n):","    return tally(n)"),5),
    (module("def wrap(fn):","    return fn","@wrap","def tally(n):","    return n","def total(n):","    return tally(n)"),7),
    (module("tally(1)","def tally(n):","    return n"),1),
    (module("def tally(n):","    return n","def total(n):","    def tally(x):","        return x","    return tally(n)"),6),
    (module("def tally(n):","    return n","def total(n):","    return tally(n), tally(n)"),4),
    (module("def tally(n):","    return n","def total(n):","    globals()['tally'] = lambda x: x","    return tally(n)"),5),
    (module("def tally(n):","    return n","def total(n):","    if n:","        return tally(n)","    return n"),5),
    (module("def tally(n):","    return n","def total(n):","    alias = tally","    return tally(n)"),5),
    (module("from bins import weigh","def tally(n):","    return n","def total(n):","    return tally(n)"),5),
    (module("def tally(n):","    return n","def total(n):","    global tally","    return tally(n)"),5),
    (module("def total(n):","    return tally(n)","def tally(n):","    return n"),2),
    (module("def tally(n=4):","    return n","def total(n):","    return tally(n)"),4),
    (module("def tally(n):","    return n","def total(n):","    return getattr(n,'x') + tally(n)"),4),
])
def test_local_helper_refuses_unsupported_source(text,line):
    assert direct_local_definition(ast.parse(text),line,"tally") is None


@pytest.mark.parametrize("scoped",[False,True])
def test_exact_local_route_full_compact_and_bound_proof(tmp_path,scoped):
    root=tmp_path/"work";root.mkdir();source=root/"grove.py";source.write_text(GOOD,encoding="utf8")
    if scoped:
        (root/".projectmap").mkdir()
        (root/".projectmap/release.json").write_text(json.dumps({"schema":1,"active":"only","profiles":{"only":{"version":"1","pins":{"grove.py":sha(source)}}}}),encoding="utf8")
    assert update(root)==0
    g=Graph(root,root/DEFAULT_GRAPH);server=configure(root,None)
    coord=call_occurrences(GOOD,4,"tally")[0]["utf16"]
    def rpc(name,args):
        a=server.handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}},g)
        b=server.handle({"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"tool_invoke","arguments":{"name":name,"arguments":args}}},g,compact_catalog=True)
        assert a["result"]==b["result"]
        return a["result"]
    result=rpc("explore",{"query":"tally","at":"grove.py:4","at_utf16":coord})
    assert not result["isError"]
    row=json.loads(result["content"][0]["text"])
    assert row["status"] in {"confirmed","route_confirmed"}
    if row["status"]=="confirmed":assert row["target"]["basis"]=="native_local_definition"
    else:assert row["route"]["route_basis"]=="native_local_definition"
    req=row["source_request"];req["max_tokens"]=4096
    reply=rpc("get_symbol_source",req);assert not reply["isError"]
    value=json.loads(reply["content"][0]["text"])
    assert value["path"]=="grove.py" and value["span"]==[1,2]
    assert value["call_site"]["binding_status"]=="native_local_definition"
    assert value["call_site"]["utf16"]==coord and value["call_site"]["local_definition"]["target_span"]==[1,2]
    assert rpc("get_symbol_source",dict(req,expected_proof="0"*64))["isError"]
    bad=rpc("get_symbol_source",dict(req,at_utf16=[coord[0],coord[1],coord[2]+1]));assert bad["isError"]
    source.write_text(GOOD+"# changed",encoding="utf8")
    assert rpc("get_symbol_source",req)["isError"]
