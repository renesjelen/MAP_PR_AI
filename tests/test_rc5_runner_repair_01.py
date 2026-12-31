"""Focused source-only candidate controls. NOT RUN; requires authorized stand.

Uses the existing frozen RC5 disposable fixture when copied into a lab checkout.
"""
import json
import sys

import pytest
from projectmap import check_import, check_runner, worklog
from projectmap.freshness import sha
from test_handoff_resume_usability_dev01 import repo
from test_scope_workflow_dev03 import call


CHECK='task/unit'
TASK='runner-repair'


def prepared(tmp_path,monkeypatch):
    root,_=repo(tmp_path,monkeypatch)
    contract=dict(argv=['@python','-c','print("RUNNER_FIXTURE_OK")'],
                  expect='RUNNER_FIXTURE_OK',timeout=10,dependencies=['app.py'])
    call(root,'task_prepare',{'task':TASK,'paths':['app.py'],'check_ids':['unit'],
                             'check_commands':{CHECK:contract}},save=True)
    call(root,'change_review',{'task':TASK},save=True)
    assert check_runner.run(root,TASK,CHECK)['recorded']=='PASS'
    assert worklog.completion(root,TASK)['statuses'][CHECK]=='PASS'
    return root


def test_failed_start_invalidates_previous_current_pass(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    home=worklog.folder(root,TASK)
    previous=(home/'evidence.json').read_bytes()
    def missing(*_):
        raise ValueError('Executable missing; fixture')
    monkeypatch.setattr(check_runner,'executable',missing)
    with pytest.raises(ValueError,match='Executable missing'):
        check_runner.run(root,TASK,CHECK)
    state=worklog.completion(root,TASK)
    assert state['statuses'][CHECK]=='NOT RUN' and not state['evidence_recorded']
    assert CHECK not in state['log_receipts']
    assert any(p.read_bytes()==previous for p in home.glob('archive-*.json'))
    assert json.loads((home/'evidence.json').read_bytes())['checks'][CHECK]['reason']=='executable_unavailable'


def test_capped_capture_and_no_pass_after_overflow(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    # Keep prior tiny marker proof valid when reducing the synthetic cap.
    monkeypatch.setattr(check_runner,'MAX_LOG',128)
    capture=check_runner.capture
    def huge(_argv,root,timeout):
        return capture([sys.executable,'-c','print("X" * 8192)'],root,timeout)
    monkeypatch.setattr(check_runner,'capture',huge)
    with pytest.raises(ValueError,match='output_limit'):
        check_runner.run(root,TASK,CHECK)
    assert worklog.completion(root,TASK)['statuses'][CHECK]=='NOT RUN'
    assert json.loads((worklog.folder(root,TASK)/'evidence.json').read_bytes())['checks'][CHECK]['reason']=='output_limit'
    assert all(p.stat().st_size<=128 for p in worklog.folder(root,TASK).glob('run-*.log'))


def test_rejected_legacy_does_not_replace_runner_index(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    home=worklog.folder(root,TASK)
    index=home/'evidence.json'
    before=index.read_bytes()
    state=worklog.completion(root,TASK)
    artifact=home/'legacy.txt'
    artifact.write_text('fixture success',encoding='utf8')
    receipt=dict(schema='projectmap.check.v1',task=TASK,check=CHECK,kind='auto',status='PASS',
                 review_digest=state['review_digest'],snapshot=state['snapshot'],exit=0,
                 command='fixture external',observed='fixture success',expected='fixture success',
                 artifact=artifact.name,artifact_sha256=sha(artifact))
    (home/'observation-legacy.json').write_text(json.dumps(receipt),encoding='utf8')
    with pytest.raises(ValueError):
        check_import.register(root,TASK,'observation-legacy.json')
    assert index.read_bytes()==before
    assert worklog.completion(root,TASK)['log_receipts'][CHECK]['runner_recorded'] is True


def test_reader_detects_new_review_generation(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    latest=worklog.latest
    calls=0
    def race(root,task,kind):
        nonlocal calls
        value=latest(root,task,kind)
        if kind=='review':
            calls+=1
            if calls>=2:
                value=dict(value,at='new generation during read')
        return value
    monkeypatch.setattr(worklog,'latest',race)
    state=worklog.completion(root,TASK)
    assert 'concurrent_change' in state['blockers']
    assert state['statuses'][CHECK]=='NOT RUN'
    assert CHECK not in state['log_receipts']


def test_cooperating_writer_lock_rejects_append(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    with worklog.task_lock(root,TASK):
        with pytest.raises(ValueError):
            worklog.append(root,TASK,'change_review',{})
