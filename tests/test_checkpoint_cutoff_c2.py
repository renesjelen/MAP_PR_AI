"""Open developer cutoff controls, no closed receiver trials."""
import json
import os

import pytest

from projectmap import check_runner, checkpoint_task, handoff_bundle as hb, worklog
from projectmap.checkpoint_cutoff import inspect
from projectmap.freshness import update,sha
from test_handoff_resume_usability_dev01 import repo
from test_scope_workflow_dev03 import call


TASK="cutoff"
CHECK="task/unit"


def fixture(tmp_path,monkeypatch,expect=2):
    root,git=repo(tmp_path,monkeypatch)
    (root/"notes.md").write_text(
        "[map:cutoff:goal] Preserve the expected function return.\n"
        "[map:cutoff:constraint] Preserve interface.\n"
        "[map:cutoff:decision] Return two in the open fixture.\n"
        "[map:cutoff:last_result] Read the actual check receipt.\n"
        "[map:cutoff:next_effect] Inspect continuation.\n",encoding="utf8")
    git("add","--","notes.md");git("commit","-m","authored notes")
    assert update(root)==0
    contract={"argv":["@python","-c",'from pathlib import Path; import ast; assert ast.parse(Path("app.py").read_text()).body[0].body[0].value.value=='+str(expect)+'; print("CUTOFF_OK")'],
              "expect":"CUTOFF_OK","timeout":10,"dependencies":["app.py"]}
    call(root,"task_prepare",{"task":TASK,"paths":["app.py","notes.md"],"check_ids":["unit"],"check_commands":{CHECK:contract}},save=True)
    (root/"app.py").write_text("def f():\n    return 2\n",encoding="utf8")
    call(root,"change_review",{"task":TASK},save=True)
    assert update(root)==0
    return root


def checkpoint(root):
    cp=checkpoint_task.save(root,TASK,[])
    assert cp["checkpoint_cutoff"]["status"]=="CURRENT"
    return cp


def test_strict_checkpoint_and_later_pass_not_transferred(tmp_path,monkeypatch):
    root=fixture(tmp_path,monkeypatch)
    assert check_runner.run(root,TASK,CHECK)["recorded"]=="PASS"
    advice=check_runner.advice(root,TASK)
    assert isinstance(advice,dict)
    cp=checkpoint(root)
    assert cp["checkpoint_cutoff"]["checks_at_switch"]=={CHECK:"PASS"}
    pub=hb.publish(root,TASK)
    assert pub["transfer"]["strict_ready"]
    body=root/pub["artifacts"]["handoff.json"];pointer=body.parent.parent/"current.json"
    old=pointer.read_bytes();old_pack=body.read_bytes()
    again=hb.publish(root,TASK)
    assert again["status"]=="UNCHANGED" and again["transfer"]["strict_ready"]
    os.utime(root/"app.py",None)
    assert hb.status(root,TASK)["status"]=="CURRENT_GENERATION"
    assert check_runner.run(root,TASK,CHECK)["recorded"]=="PASS"
    state=call(root,"task_resume",{"task":TASK})
    fence=state["transfer_index"]["checkpoint_cutoff"]
    assert fence["status"]=="STALE" and "evidence_sha256" in fence["reasons"]
    assert fence["checks_at_switch"]=={CHECK:"PASS"}
    with pytest.raises(ValueError,match="Checkpoint cutoff changed"):
        hb.publish(root,TASK)
    assert hb.status(root,TASK)["status"]=="HISTORIC_OR_STALE"
    assert pointer.read_bytes()==old and body.read_bytes()==old_pack
    checkpoint(root)
    assert hb.publish(root,TASK)["generation"]!=pub["generation"]
    assert body.read_bytes()==old_pack


def test_future_proposal_is_not_prior_checkpoint(tmp_path,monkeypatch):
    root=fixture(tmp_path,monkeypatch)
    assert check_runner.run(root,TASK,CHECK)["recorded"]=="PASS"
    checkpoint(root);pub=hb.publish(root,TASK)
    body=root/pub["artifacts"]["handoff.json"];old=body.read_bytes()
    call(root,"record_lesson",{"task":TASK,"paths":["app.py"],"source":"notes.md","summary":"FUTURE_ANSWER_MARKER","reason":"open test"},save=True)
    fence=inspect(root,TASK,worklog.latest(root,TASK,"handoff"))
    assert fence["status"]=="STALE" and "event_prefix_sha256" in fence["reasons"]
    with pytest.raises(ValueError,match="Checkpoint cutoff changed"):hb.publish(root,TASK)
    assert body.read_bytes()==old and b"FUTURE_ANSWER_MARKER" not in old
    status=hb.status(root,TASK)
    assert status["status"]=="HISTORIC_OR_STALE" and "handoff" not in status


def test_two_fails_do_not_become_success(tmp_path,monkeypatch):
    root=fixture(tmp_path,monkeypatch,expect=3)
    a=check_runner.run(root,TASK,CHECK);b=check_runner.run(root,TASK,CHECK)
    assert a["recorded"]==b["recorded"]=="FAIL" and a["output"]!=b["output"]
    cp=checkpoint(root)
    assert cp["checkpoint_cutoff"]["checks_at_switch"]=={CHECK:"FAIL"}
    pub=hb.publish(root,TASK)
    assert not pub["transfer"]["strict_ready"]
    assert "unresolved_check:"+CHECK in pub["transfer"]["strict_blockers"]
    assert not pub["transfer"]["execution_verified"]


def test_cutoff_stale_on_source_delete_or_note_change(tmp_path,monkeypatch):
    root=fixture(tmp_path,monkeypatch)
    assert check_runner.run(root,TASK,CHECK)["recorded"]=="PASS"
    checkpoint(root);pub=hb.publish(root,TASK)
    pointer=(root/pub["artifacts"]["handoff.json"]).parent.parent/"current.json"
    old=pointer.read_bytes()
    (root/"app.py").unlink()
    state=inspect(root,TASK,worklog.latest(root,TASK,"handoff"))
    assert state["status"]=="STALE" and "source_snapshot" in state["reasons"]
    with pytest.raises((ValueError,OSError)):hb.publish(root,TASK)
    assert pointer.read_bytes()==old
