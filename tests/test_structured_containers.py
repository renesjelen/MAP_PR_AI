"""Developer-only bounded literal container possibilities; no acceptance fixtures."""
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
    return {a["to"]["symbol_id"] for a in row["alternatives"]}


@pytest.mark.parametrize("literal",["(load,store)","[load,store]","{'r': load, 'w': store}"])
def test_finite_unknown_key_or_index(tmp_path,literal):
    text="from source import load,store\ndef run(key):\n    actions = "+literal+"\n    return actions[key]()\n"
    g=graph(tmp_path,{"dispatcher.py":text,"source.py":"def load(): pass\ndef store(): pass\n"})
    result=nav(g,"dispatcher.py:4:actions[key]")
    row=result["report"]["claims"][0]
    assert result["status"]=="warning" and row["status"]=="uncertain"
    assert targets(row)=={"sym:source.py::load","sym:source.py::store"}
    assert row["reason"]=="multiple_source_bound_possibilities"
    assert row["unknown_reason"]=="possible_invalid_or_missing_container_key"
    for alt in row["alternatives"]:
        assert alt["status"]=="possible" and alt["basis"]=="static_lexical_source"
        assert any(w["path"]=="dispatcher.py" and w["lines"]==[3,3] and w["text_digest"] for w in alt["bindings"])
        assert alt["via"][0]["lines"]==[1,1]
        assert alt["to"]["file_input_digest"]


@pytest.mark.parametrize("literal,selector,target",[
    ("(first,second)","actions[0]","first"),
    ("[first,second]","actions[-1]","second"),
    ("{'a':first,'b':second}","actions['b']","second")])
def test_constant_selection_remains_possible(tmp_path,literal,selector,target):
    text="def first(): pass\ndef second(): pass\ndef run():\n    actions = "+literal+"\n    return "+selector+"()\n"
    g=graph(tmp_path,{"m.py":text})
    row=nav(g,"m.py:5:"+selector)["report"]["claims"][0]
    assert targets(row)=={"sym:m.py::"+target}
    assert row["reason"]=="untrusted_single_source_possibility" and row["status"]=="uncertain"
    with pytest.raises(ValueError):structured_report(g,{"sites":["m.py:5:"+selector]})


def test_direct_literal_and_selected_alias(tmp_path):
    g=graph(tmp_path,{"m.py":"def first(): pass\ndef second(): pass\ndef run(key):\n    routes = (first,second)\n    chosen = routes[key]\n    return chosen()\ndef direct(key):\n    return {'a':first,'b':second}[key]()\n"})
    for site in ("m.py:6:chosen","m.py:8:{'a':first,'b':second}[key]"):
        row=nav(g,site)["report"]["claims"][0]
        assert targets(row)=={"sym:m.py::first","sym:m.py::second"}
        assert row["status"]=="uncertain"


@pytest.mark.parametrize("literal,selector,reason",[
    ("(first,second)","actions[7]","invalid_or_missing_container_key"),
    ("{'a':first,'b':second}","actions['missing']","invalid_or_missing_container_key"),
    ("{'a':first,'a':second}","actions[key]","unsupported_or_duplicate_container_key"),
    ("(first, unknown())","actions[key]","unsupported_dynamic_container_value"),
    ("(first,second)","actions[:1]","unsupported_container_slice")])
def test_invalid_or_unproven_container(tmp_path,literal,selector,reason):
    text="def first(): pass\ndef second(): pass\ndef run(key,unknown):\n    actions = "+literal+"\n    return "+selector+"()\n"
    g=graph(tmp_path,{"m.py":text})
    row=nav(g,"m.py:5:"+selector)["report"]["claims"][0]
    assert not row["alternatives"] and row["status"]=="uncertain"
    assert row["unknown_reason"]==reason


@pytest.mark.parametrize("mutation",["actions.append(second)","actions[0] = second","consume(actions)","other = actions"])
def test_mutation_or_escape_refused(tmp_path,mutation):
    text="def first(): pass\ndef second(): pass\ndef run(key,consume):\n    actions = [first,second]\n    "+mutation+"\n    return actions[key]()\n"
    g=graph(tmp_path,{"m.py":text})
    row=nav(g,"m.py:6:actions[key]")["report"]["claims"][0]
    assert row["alternatives"]==[] and row["status"]=="uncertain"
    assert row["unknown_reason"]=="container_mutation_escape_or_nonunique_binding"


def test_scope_and_foreign_and_changed_container(tmp_path):
    files={"driver.py":"from open_source import run as left\nfrom closed_source import run as right\ndef pick(key):\n    table={'left':left,'right':right}\n    return table[key]()\n","open_source.py":"def run(): pass\n","closed_source.py":"def run(): pass\n"}
    g=graph(tmp_path/"one",files)
    foreign=graph(tmp_path/"two",files)
    claim=build_claim(g,"driver.py",5,"table[key]")
    assert len(claim["alternatives"])==2 and verify_uncertain_claim(g,claim)==claim
    with pytest.raises(ValueError):verify_uncertain_claim(foreign,claim)
    scoped=scoped_graph(g,{"pins":{"driver.py","open_source.py"}})
    row=nav(scoped,"driver.py:5:table[key]")["report"]["claims"][0]
    assert targets(row)=={"sym:open_source.py::run"} and "closed_source.py" not in wire(row)
    assert "unresolved_or_unavailable_binding" in row["unknown_reason"]
    assert row["reason"]=="untrusted_single_source_possibility"
    (g.root/"driver.py").write_text(files["driver.py"].replace("'right':right","'right':left"),encoding="utf8")
    with pytest.raises(ValueError):verify_uncertain_claim(g,claim)
    assert nav(g,"driver.py:5:table[key]")["report"] is None


def test_forged_singleton_container_report_refused(tmp_path):
    g=graph(tmp_path,{"m.py":"def x(): pass\ndef y(): pass\ndef run(key):\n    table=(x,y)\n    return table[key]()\n"})
    selector="m.py:5:table[key]"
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
        assert failure["attempts"][0]["issues"] and failure["cost"]["repair_attempts"]==int(repair)

