"""Open developer controls, not evidence from a running language server."""
import copy
import json

import pytest

from projectmap.structured_report import structured_report
from projectmap.task_tools import digest
from projectmap.release import scoped_graph
from test_structured_claim import graph_at, FILES

SITE = "consumer.py:3:dispatch"

def point(row, col):
    return {"line": row, "character": col}

def span(row, start, end):
    return {"start": point(row, start), "end": point(row, end)}

def case(tmp_path, encoding="utf-16", multiple=False):
    files = dict(FILES)
    body = "    note = '🦊'; return dispatch()"
    if multiple:
        body += ", dispatch()"
    files["consumer.py"] = "from gateway import submit as dispatch\ndef execute():\n" + body + "\n"
    g = graph_at(tmp_path, files)
    report = json.loads(structured_report(g, {"sites": [SITE], "mode": "navigate"}))["report"]
    claim = report["claims"][0]
    codec, width = {"utf-8": ("utf8", 1), "utf-16": ("utf-16-le", 2), "utf-32": ("utf-32-le", 4)}[encoding]
    at = len(body[:body.index("dispatch")].encode(codec)) // width
    uri = lambda path: (tmp_path / path).as_uri()
    row = {"claim_id": claim["claim_id"], "input_digest":claim["input_digest"],
           "uri":uri("consumer.py"), "position":point(2, at), "available":True,
           "definitions":[{"uri":uri("gateway/engine.py"), "range":span(0,4,9)}],
           "references": [{"uri":uri("consumer.py"), "range":span(2,at,at+8)}],
           "diagnostics":[{"range":span(2,at,at+8), "severity":2, "message":"Untrusted payload must not appear"}]}
    doc = {"schema":"projectmap.lsp-observations.v2", "provider":{"name":"fixture-lsp","version":"1.0"},
           "graph_revision":report["graph_revision"], "index_digest":"a"*64, "encoding":encoding,
           "documents":[{"uri":uri(p), "text_digest":digest(t), "saved":True, "version":1} for p,t in files.items()],
           "observations":[row]}
    return g, report, doc

def run(g, doc, mode="navigate"):
    return json.loads(structured_report(g, {"sites":[SITE], "mode":mode,
                                          "observations_json":json.dumps(doc,ensure_ascii=False)}))

@pytest.mark.parametrize("encoding",["utf-8","utf-16","utf-32"])
def test_match_and_role_contract(tmp_path,encoding):
    g, report, doc = case(tmp_path, encoding)
    actual = run(g, doc, "verify")
    assert actual["status"] == "verified" and actual["report"] == report
    check = actual["crosscheck"]
    row = check["observations"][0]
    assert row["status"] == "MATCH" and row["target"]["symbol_id"] == "sym:gateway/engine.py::write"
    assert row["references"][0]["relation"] == "reference_advisory"
    assert row["diagnostics"][0]["relation"] == "diagnostic_advisory"
    assert "Untrusted payload" not in json.dumps(actual)
    assert check["provenance"]["provider_authentication"] == "caller_supplied_unverified"
    assert check["proves_execution"] is False
    assert row["target"]["codepoint_range"] == [[0,4],[0,9]]

def test_location_link(tmp_path):
    g, report, doc = case(tmp_path)
    row=doc["observations"][0]
    at=row["position"]["character"]
    row["definitions"]=[{"targetUri":row["definitions"][0]["uri"],
        "targetRange":{"start":point(0,0),"end":point(1,13)},
        "targetSelectionRange":span(0,4,9),"originSelectionRange":span(2,at,at+8)}]
    assert run(g, doc)["crosscheck"]["observations"][0]["status"] == "MATCH"
    row["definitions"][0]["originSelectionRange"]=span(2,at-1,at+8)
    assert run(g, doc)["crosscheck"]["observations"][0]["status"]=="DIFFERENT_POSITION"

@pytest.mark.parametrize("change,status",[
    ("unavailable","PROVIDER_UNAVAILABLE"),("stale","STALE_SNAPSHOT"),
    ("stale_doc","STALE_DOCUMENT"),("unsaved","UNSAVED_DOCUMENT"),
    ("no_doc","NO_DOCUMENT"),("foreign","OUTSIDE_SCOPE"),("net","OUTSIDE_SCOPE"),
    ("wrong_target","DIFFERENT_TARGET"),("wrong_position","DIFFERENT_POSITION"),
    ("wrong_range","DIFFERENT_POSITION"),("split_surrogate","DIFFERENT_POSITION"),
    ("none","NO_EXTERNAL_TARGET"),("multiple","AMBIGUOUS")])
def test_refusal(tmp_path,change,status):
    g, report, doc = case(tmp_path)
    row=doc["observations"][0]
    if change=="unavailable": row["available"]=False
    elif change=="stale": doc["graph_revision"]="0"*64
    elif change=="stale_doc": doc["documents"][3]["text_digest"]="f"*64
    elif change=="unsaved": doc["documents"][0]["saved"]=False
    elif change=="no_doc": doc["documents"].pop(0)
    elif change=="foreign": row["definitions"][0]["uri"]=(tmp_path.parent/"secret.private").as_uri()
    elif change=="net": row["definitions"][0]["uri"]="file://unknown-server/secret.private"
    elif change=="wrong_target": row["definitions"][0]["uri"]=(tmp_path/"other.py").as_uri()
    elif change=="wrong_position": row["position"]=point(2,0)
    elif change=="split_surrogate": row["position"]=point(2,13)
    elif change=="wrong_range": row["definitions"][0]["range"]=span(0,0,3)
    elif change=="none": row["definitions"]=[]
    elif change=="multiple": row["definitions"]*=2
    actual=run(g, doc)
    assert actual["status"]=="warning" and actual["report"]==report
    assert actual["crosscheck"]["observations"][0]["status"]==status
    assert "secret.private" not in json.dumps(actual)
    with pytest.raises(ValueError):
        run(g,doc,"verify")

def test_same_line_never_promoted(tmp_path):
    g, report, doc = case(tmp_path, multiple=True)
    actual=run(g,doc)
    assert actual["status"]=="warning"
    assert actual["report"]["claims"][0]["status"]=="uncertain"
    assert actual["crosscheck"]["observations"][0]["status"]=="LOCAL_UNRESOLVED"

def test_duplicate_and_invalid_shape(tmp_path):
    g, _, doc = case(tmp_path)
    duplicate=copy.deepcopy(doc)
    duplicate["observations"]*=2
    with pytest.raises(ValueError): run(g,duplicate)
    duplicate=copy.deepcopy(doc)
    duplicate["documents"]+=duplicate["documents"][:1]
    with pytest.raises(ValueError): run(g,duplicate)
    doc["observations"][0]["position"]["character"]=True
    with pytest.raises(ValueError): run(g,doc)

def test_legacy_observation(tmp_path):
    g, report, _ = case(tmp_path)
    claim=report["claims"][0]
    target=claim["transitions"][-1]
    old = [{"provider":"lsp",**claim["selector"],"input_digest":claim["input_digest"],
            "targets":[{"path":target["path"],"line":target["lines"][0],"file_text_digest":target["file_text_digest"]}]}]
    assert run(g,old,"verify")["crosscheck"]["observations"][0]["status"]=="MATCH"

def test_ts_provider_coordinates_and_digests(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from projectmap import ts_links
    from projectmap.scip_wire import Index
    texts={"a.ts":"function f() {}", "b.ts":"f()"}
    idx=Index()
    idx.metadata.project_root=tmp_path.as_uri()
    idx.metadata.tool_info.name="scip-typescript"
    idx.metadata.tool_info.version="1.0"
    for path,col,role in [("a.ts",9,1),("b.ts",0,0)]:
        doc=idx.documents.add(relative_path=path,text=texts[path],position_encoding=2)
        doc.occurrences.add(symbol="pkg/f",range=[0,col,col+1],symbol_roles=role)
    nodes={"file:"+p:dict(kind="file") for p in texts}
    nodes["id"]=dict(kind="symbol",path="a.ts",line=1,label="f",id="id")
    g=SimpleNamespace(root=tmp_path,nodes=nodes)
    monkeypatch.setattr(ts_links,"_checked",lambda g,p:texts[p])
    result=ts_links.decode(g,idx)
    row=result["references"][0]
    assert row["source_text_digest"]==digest(texts["b.ts"])
    assert row["target_text_digest"]==digest(texts["a.ts"])
    assert row["definition_range"]==[0,9,10] and row["definition_position_encoding"]==2
    assert row["relation"]=="reference_advisory" and result["proves_execution"] is False
    assert result["provider"]=={"kind":"scip","name":"scip-typescript","version":"1.0"}
