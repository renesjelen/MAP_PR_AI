"""Open source-only controls, never an independent acceptance verdict."""
import json
from pathlib import Path

import pytest

from projectmap import check_runner, worklog
from projectmap.continuation_tools import explain
from projectmap.freshness import sha, update
from projectmap.line_decisions import strict_json
from test_handoff_resume_usability_dev01 import repo
from test_scope_workflow_dev03 import call


KINDS=["goal","constraint","failed_hypothesis","decision","rejection_reason","decision"]


def fixture(tmp_path,monkeypatch,*,ambiguous=False,wrong_commit=False,missing_reason=False,duplicate_key=False):
    root,git=repo(tmp_path,monkeypatch)
    (root/"app.py").write_text("def left():\n    return 2\n\ndef right():\n    return 20\n",encoding="utf8")
    git("add","--","app.py");git("commit","-m","fixture changes")
    commit=git("rev-parse","HEAD").decode().strip()
    for task,line in (("left",2),("right",2 if ambiguous else 5)):
        metadata={"schema":"projectmap.line-decision.v1","task":task,"path":"app.py","lines":[line,line],
                  "source_sha256":sha(root/"app.py"),"commit":"0"*40 if wrong_commit and task=="left" else commit,
                  "refs":{"goal":1,"constraint":2,"failed_hypothesis":3,"decision":4,"rejection_reason":5},
                  "check_ids":["task/unit"]}
        if missing_reason and task=="left":
            del metadata["refs"]["rejection_reason"]
        raw=json.dumps(metadata,separators=(",",":"))
        if duplicate_key and task=="left":
            raw=raw[:-1]+',"task":"left"}'
        (root/(task+".md")).write_text("\n".join(["Explicit goal","Explicit constraint","Rejected candidate",
           "Explicit accepted implementation proposal","Explicit reason for rejection","[map:"+task+":decision] "+raw])+"\n",encoding="utf8")
    git("add","--","left.md","right.md");git("commit","-m","authored links")
    assert update(root)==0
    return root,git


def prepare(root,task,*,run_check=True,notes=True):
    value=2 if task=="left" else 20
    contract={"argv":["@python","-c",'from pathlib import Path; import ast; f=next(n for n in ast.parse(Path("app.py").read_text()).body if isinstance(n,ast.FunctionDef) and n.name=="'+task+'"); assert f.body[0].value.value=='+str(value)+'; print("LINE_FIXTURE_OK")'],
              "expect":"LINE_FIXTURE_OK","timeout":10,"dependencies":["app.py"]}
    call(root,"task_prepare",{"task":task,"paths":["app.py","left.md","right.md"],
        "check_ids":["unit"],"check_commands":{"task/unit":contract}},save=True)
    call(root,"change_review",{"task":task},save=True)
    if run_check:
        assert check_runner.run(root,task,"task/unit")["recorded"]=="PASS"
    refs=[{"kind":kind,"path":task+".md","line":i,"sha256":sha(root/(task+".md"))}
          for i,kind in enumerate(KINDS,1)] if notes else []
    call(root,"agent_handoff",{"task":task,"summary":"Explicit open fixture","next":"Inspect",
                              "note_refs":refs},save=True)


def test_same_file_two_tasks_explicit_line_and_current_check(tmp_path,monkeypatch):
    root,_=fixture(tmp_path,monkeypatch)
    prepare(root,"left");prepare(root,"right")
    for line,task in ((2,"left"),(5,"right")):
        result=explain(root,"app.py",line)
        assert {x["task"] for x in result["candidates"]}=={"left","right"}
        assert result["attribution"]=="EXPLICIT_AUTHORED_ASSOCIATION"
        assoc,=result["decision_associations"]
        assert assoc["task"]==task and assoc["line_blame_matches"]
        assert not assoc["missing_references"]
        assert {"goal","constraint","failed_hypothesis","decision","rejection_reason"}==set(assoc["supporting_references"])
        assert assoc["verification"]["status"]=="CURRENT_RECORDED_PASS"
        assert not assoc["verification"]["execution_attested"] and assoc["author_approval"]=="UNKNOWN"
        assert "Explicit reason for rejection" not in json.dumps(result)
    assert explain(root,"app.py",1)["attribution"]=="UNKNOWN"
    resume=call(root,"task_resume",{"task":"left"})
    link,=resume["transfer_index"]["line_decisions"]
    assert link["status"]=="CURRENT_DECLARATION_NEEDS_LINE_BLAME"
    assert not link["line_blame_matches"] and link["verification"]["status"]=="UNKNOWN"


def test_ambiguous_explicit_claims_never_pick_one(tmp_path,monkeypatch):
    root,_=fixture(tmp_path,monkeypatch,ambiguous=True)
    prepare(root,"left",run_check=False);prepare(root,"right",run_check=False)
    result=explain(root,"app.py",2)
    assert result["attribution"]=="AMBIGUOUS_AUTHORED_ASSOCIATIONS"
    assert len(result["decision_associations"])==2


@pytest.mark.parametrize("kind",["wrong_commit","duplicate_key","no_note"])
def test_missing_or_invalid_explicit_record(tmp_path,monkeypatch,kind):
    root,_=fixture(tmp_path,monkeypatch,**({kind:True} if kind!="no_note" else {}))
    prepare(root,"left",run_check=False,notes=kind!="no_note")
    result=explain(root,"app.py",2)
    assert result["attribution"]=="UNKNOWN" and not result["decision_associations"]
    assert result["candidates"]


def test_stale_note_source_and_unverified_check(tmp_path,monkeypatch):
    root,git=fixture(tmp_path,monkeypatch,missing_reason=True)
    prepare(root,"left",run_check=False)
    assoc,=explain(root,"app.py",2)["decision_associations"]
    assert assoc["verification"]["status"]=="UNKNOWN"
    assert "rejection_reason" in assoc["missing_references"]
    (root/"left.md").write_text("changed unpinned material",encoding="utf8")
    assert not explain(root,"app.py",2)["decision_associations"]
    (root/"app.py").write_text("def left(): return 3\n",encoding="utf8")
    assert explain(root,"app.py",2)["reason"]=="working_file_changed"


def test_legacy_pass_does_not_verify_execution(tmp_path,monkeypatch):
    root,_=fixture(tmp_path,monkeypatch)
    prepare(root,"left")
    from projectmap.line_decisions import verification
    plan=worklog.latest(root,"left","plan");review=worklog.latest(root,"left","review");handoff=worklog.latest(root,"left","handoff")
    unrelated=verification(root,"left",plan,review,handoff,["task/unit"],"right.md")
    assert unrelated["status"]=="UNKNOWN" and not unrelated["checks"][0]["source_dependency_declared"]
    original=worklog.completion
    def legacy(root,task):
        state=original(root,task)
        state["log_receipts"]["task/unit"]["runner_recorded"]=False
        state["log_receipts"]["task/unit"]["bound"]=False
        return state
    monkeypatch.setattr(worklog,"completion",legacy)
    assoc,=explain(root,"app.py",2)["decision_associations"]
    assert assoc["verification"]["status"]=="UNKNOWN"
    assert assoc["verification"]["checks"][0]["status"]=="PASS"
    assert not assoc["verification"]["checks"][0]["bound"]


def test_strict_json_rejects_duplicate_and_nonfinite():
    with pytest.raises(ValueError): strict_json('{"task":"a","task":"b"}')
    with pytest.raises(ValueError): strict_json('{"value":NaN}')
