"""Generic source-only hypotheses tests; no judge fixture or expected score."""
import copy
import json

import pytest

from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.structured_claim import build_claim, verify_claim, verify_uncertain_claim
from projectmap.structured_report import structured_report, wire


def graph(root, files):
    for name,text in files.items():
        p=root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(text,encoding="utf8")
    index=root/".projectmap/out/graph.json"
    index.parent.mkdir(parents=True,exist_ok=True)
    index.write_text(json.dumps(build_graph(root,history_limit=0)),encoding="utf8")
    return Graph(root,index)


def nav(g,selector,**args):
    return json.loads(structured_report(g,{"sites":[selector],"mode":"navigate",**args}))


def targets(row):
    return {x["to"]["symbol_id"] for x in row["alternatives"]}


def test_conditional_assignment_two_source_targets(tmp_path):
    g=graph(tmp_path,{"entry.py":"def first(): return 1\ndef second(): return 2\ndef choose(flag):\n    handler = first if flag else second\n    return handler()\n"})
    claim=build_claim(g,"entry.py",5,"handler")
    assert claim["status"]=="uncertain" and claim["to"] is None
    assert claim["reason"]=="multiple_source_bound_possibilities"
    assert targets(claim)=={"sym:entry.py::first","sym:entry.py::second"}
    for row in claim["alternatives"]:
        assert row["status"]=="possible" and row["basis"]=="static_lexical_source"
        assert row["bindings"][0]["lines"]==[4,4] and row["bindings"][0]["text_digest"]
        assert row["to"]["file_input_digest"] and row["alternative_id"]
    assert verify_uncertain_claim(g,claim)==claim
    with pytest.raises(ValueError):verify_claim(g,claim)
    output=nav(g,"entry.py:5:handler")
    assert output["status"]=="warning" and targets(output["report"]["claims"][0])==targets(claim)


def test_branch_import_and_alias_chain(tmp_path):
    g=graph(tmp_path,{"app.py":"def pick(flag):\n    if flag:\n        from east import work as action\n    else:\n        from west import work as action\n    alias = action\n    return alias()\n","east.py":"def work(): return 1\n","west.py":"def work(): return 2\n"})
    row=nav(g,"app.py:7:alias")["report"]["claims"][0]
    assert targets(row)=={"sym:east.py::work","sym:west.py::work"}
    assert {tuple(a["via"][0]["lines"]) for a in row["alternatives"]}=={(3,3),(5,5)}
    assert all(a["bindings"][0]["lines"]==[6,6] for a in row["alternatives"])


def test_branch_assignments_two_targets(tmp_path):
    g=graph(tmp_path,{"main.py":"def red(): pass\ndef blue(): pass\ndef select(flag):\n    if flag:\n        callback = red\n    else:\n        callback = blue\n    return callback()\n"})
    row=nav(g,"main.py:8:callback")["report"]["claims"][0]
    assert targets(row)=={"sym:main.py::red","sym:main.py::blue"}
    assert {tuple(a["bindings"][0]["lines"]) for a in row["alternatives"]}=={(5,5),(7,7)}


def test_expression_selector_and_unsupported_dynamic(tmp_path):
    g=graph(tmp_path,{"source.py":"def east(): pass\ndef west(): pass\ndef run(flag, lookup, key, receiver):\n    (east if flag else west)()\n    lookup[key]()\n    receiver.send()\n    lookup()()\n"})
    branch=nav(g,"source.py:4:(east if flag else west)")["report"]["claims"][0]
    assert targets(branch)=={"sym:source.py::east","sym:source.py::west"}
    for site,reason in [("source.py:5:lookup[key]","unsupported_dynamic_callable_expression"),("source.py:6:receiver.send","receiver_binding_unresolved"),("source.py:7:lookup()","unsupported_dynamic_callable_expression")]:
        result=nav(g,site)
        assert result["status"]=="warning"
        row=result["report"]["claims"][0]
        assert row["status"]=="uncertain" and row["alternatives"]==[] and row["unknown_reason"]==reason
        assert row["origin"]["lines"][0] in (5,6,7)


def test_unknown_branch_not_exclusive_and_scope_denial(tmp_path):
    g=graph(tmp_path,{"select.py":"from left import use as first\nfrom hidden import use as second\ndef run(flag):\n    fn = first if flag else second\n    return fn()\n","left.py":"def use(): return 3\n","hidden.py":"def use(): return 8\n"})
    limited=scoped_graph(g,{"pins":{"select.py","left.py"}})
    row=nav(limited,"select.py:5:fn")["report"]["claims"][0]
    assert targets(row)=={"sym:left.py::use"}
    assert row["reason"]=="untrusted_single_source_possibility"
    assert row["unknown_reason"]=="unresolved_or_unavailable_binding"
    assert "hidden.py" not in wire(row)
    with pytest.raises(ValueError):structured_report(limited,{"sites":["select.py:5:fn"]})
    with pytest.raises(ValueError):nav(limited,"hidden.py:1:use")


def test_local_shadow_and_overwritten_assignment(tmp_path):
    g=graph(tmp_path,{"m.py":"def initial(): pass\ndef latest(): pass\ndef select():\n    alias = initial\n    alias = latest\n    return alias()\ndef shadow(initial):\n    return initial()\n"})
    current=nav(g,"m.py:6:alias")["report"]["claims"][0]
    assert targets(current)=={"sym:m.py::latest"} and current["reason"]=="untrusted_single_source_possibility"
    shadow=nav(g,"m.py:8:initial")["report"]["claims"][0]
    assert shadow["alternatives"]==[] and shadow["status"]=="uncertain"


def test_forged_exclusive_visible_report_never_verified(tmp_path):
    g=graph(tmp_path,{"m.py":"def a(): pass\ndef b(): pass\ndef choose(flag):\n    fn = a if flag else b\n    return fn()\n"})
    selector="m.py:5:fn"
    result=nav(g,selector)
    draft=copy.deepcopy(result["report"])
    row=draft["claims"][0]
    row["alternatives"].pop()
    row["status"]="verified"
    row["confidence"]="static_unique"
    for repair in (False,True):
        with pytest.raises(ValueError) as err:
            structured_report(g,{"sites":[selector],"draft":wire(draft),"repair":repair})
        failure=json.loads(str(err.value))
        assert failure["status"]=="rejected" and failure["report"] is None
        assert failure["cost"]["repair_attempts"]==int(repair)
        assert failure["attempts"][0]["issues"]
    repaired=nav(g,selector,draft=wire(draft),repair=True)
    assert repaired["status"]=="warning" and len(repaired["report"]["claims"][0]["alternatives"])==2


def test_stale_alternative_never_emitted(tmp_path):
    g=graph(tmp_path,{"caller.py":"from worker import a,b\ndef choose(flag):\n    cb = a if flag else b\n    return cb()\n","worker.py":"def a(): pass\ndef b(): pass\n"})
    row=build_claim(g,"caller.py",4,"cb")
    assert len(row["alternatives"])==2
    (tmp_path/"worker.py").write_text("def a(): pass\n",encoding="utf8")
    with pytest.raises(ValueError):verify_uncertain_claim(g,row)
    assert nav(g,"caller.py:4:cb")["report"] is None

