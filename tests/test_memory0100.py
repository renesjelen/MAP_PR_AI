"""Engineering memory. All reviewer identities below are synthetic."""
from pathlib import Path
import json
import shutil
import pytest
from projectmap import memory, worklog
from projectmap.freshness import update, verify, metadata, MEMORY
from projectmap.workflow import dispatch, policy, match
from projectmap.mcp_server import Graph


@pytest.fixture
def repo(tmp_path):
    root=tmp_path/'Тест'
    shutil.copytree(Path(__file__).resolve().parents[1]/'examples/onboarding',root)
    profile=root/'.projectmap/workflow.json'
    data=json.loads(profile.read_text('utf8'))
    data['memory_reviewers']=['test-owner']
    data['checks']['memory_check']=dict(kind='manual',title='Compare two sources')
    profile.write_text(json.dumps(data),encoding='utf8')
    (root/'report.txt').write_text('Synthetic result',encoding='utf8')
    (root/'new.py').write_text('pass',encoding='utf8')
    return root


def event(day,action='propose',key='M1',**fields):
    d=dict(id=key,action=action,actor='test-owner' if action in memory.DECISIONS else 'test-agent',
           at=f'2026-01-{day:02d}T12:00:00Z',reason='Observed a repeatable issue')
    if action=='propose':
        d.update(kind='rule',summary='Check both sides',source='README.md',paths=['src/cart.py'],
                 checks=['memory_check'],retire_when='Contract replaced')
    d.update(fields)
    return d


def write(root, row):
    staged=memory.preview(root,row)
    return memory.append(root,row,staged['digest'],confirm=lambda _: True)


def query(root,name='project_memory',**args):
    return json.loads(dispatch(name,Graph(root,root/'.projectmap/out/graph.json',lazy=True),args))


def test_history_and_explicit_human_override(repo):
    write(repo,event(1))
    write(repo,event(2,'accept'))
    with pytest.raises(ValueError):write(repo,event(3,'reject',actor='test-agent'))
    assert query(repo,as_of='2026-01-01')['items'][0]['status']=='proposed'
    state=query(repo,as_of='2026-01-02')['items'][0]
    assert state['status']=='accepted' and state['decided_by']=='test-owner'
    write(repo,event(3,'retire'))
    assert query(repo)['items'][0]['status']=='retired'
    write(repo,event(4,'reopen'))
    write(repo,event(5,'reject'))
    history=query(repo,'decision_history',subject='M1')
    assert [r['action'] for r in history['events']]==['propose','accept','retire','reopen','reject']
    assert query(repo,as_of='2026-01-02')['items'][0]['status']=='accepted'
    assert 'memory/M1' not in policy(repo)['rules']


def test_memory_becomes_check_after_acceptance(repo):
    write(repo,event(1))
    assert 'memory/M1' not in query(repo,'agent_start')['required_rules']
    assert update(repo)==0
    write(repo,event(2,'accept'))
    assert not verify(repo)['ok'] and MEMORY in verify(repo)['changes']['configuration']
    assert update(repo)==0
    start=query(repo,'agent_start',paths=['src/cart.py'])
    assert 'memory/M1' in start['required_rules'] and start['memory']['total']==1
    assert 'memory/M1' not in query(repo,'agent_start',paths=['new.py'])['required_rules']
    prepared=query(repo,'task_prepare',paths=['src/cart.py'],compact=True)
    assert prepared['required']['rule/memory_check']=='manual' and not prepared['release_authorized']
    assert query(repo,paths=['new.py'])['total']==0


def observe(day,status='PASS',scope='bench'):
    return event(day,'observe',scope=scope,result=status,revision='sample-a',source='src/cart.py',
                 target='new.py',test='tests/test_cart.py',report='report.txt')


def test_migration_proof_is_not_approval(repo):
    write(repo,event(1,kind='migration'))
    write(repo,observe(2))
    state=query(repo,'migration_status')['items'][0]
    assert state['status']=='proposed' and state['proofs']['bench']['current']
    assert 'field' not in state['proofs']
    write(repo,event(3,'accept'))
    write(repo,observe(4,'FAIL','field'))
    assert query(repo)['items'][0]['status']=='accepted'
    assert query(repo,'migration_status')['items'][0]['proofs']['field']['result']=='FAIL'
    (repo/'new.py').write_text('changed',encoding='utf8')
    p=query(repo,'migration_status')['items'][0]['proofs']['bench']
    assert p['result']=='PASS' and not p['current'] and p['changed']==['new.py']
    (repo/'report.txt').unlink()
    assert 'report.txt' in query(repo)['items'][0]['proofs']['bench']['changed']
    assert query(repo,as_of='2026-01-01')['items'][0]['proofs']=={}
    assert not query(repo,'migration_status')['release_authorized']


def test_decline_stale_preview_and_corruption(repo):
    d=event(1)
    prev=memory.preview(repo,d)
    assert not (repo/MEMORY).exists()
    with pytest.raises(ValueError):memory.append(repo,d,'0'*64)
    write(repo,d)
    accept=event(3,'accept')
    digest=memory.preview(repo,accept)['digest']
    with pytest.raises(ValueError):memory.append(repo,accept,digest,confirm=lambda _: False)
    write(repo,event(2,key='M2',kind='decision'))
    with pytest.raises(ValueError):memory.append(repo,accept,digest,confirm=lambda _: True)
    p=repo/MEMORY
    p.write_text(p.read_text('utf8').replace('Check both sides','Fake'),encoding='utf8')
    with pytest.raises(ValueError):query(repo)


@pytest.mark.parametrize('bad',[{'source':'../outside'},{'source':'.env'},{'source':'.projectmap/private-sessions/a'},
    {'source':'C:/notes.md'},{'checks':['missing']},{'at':'2026-02-30T12:00:00Z'},
    {'id':'..'},{'kind':'oops'},{'paths':[]},{'checks':[]},{'status':'accepted'}])
def test_bad_proposals(repo,bad):
    with pytest.raises(ValueError):memory.preview(repo,event(1,**bad))
    assert not (repo/MEMORY).exists()


def test_no_review_without_owner_or_without_confirmation(repo):
    write(repo,event(1))
    with pytest.raises(ValueError):memory.preview(repo,event(2,'accept',actor='unknown'))
    with pytest.raises(ValueError):memory.preview(repo,event(2,'reopen'))
    a=event(2,'accept')
    with pytest.raises(ValueError):memory.append(repo,a,memory.preview(repo,a)['digest'])
    assert query(repo)['items'][0]['status']=='proposed'


def test_private_lesson_and_history_filter(repo):
    g=Graph(repo,repo/'.projectmap/out/graph.json',lazy=True)
    entry=json.loads(dispatch('record_lesson',g,dict(task='P1',source='README.md',summary='Private text',
         reason='Private reason',paths=['src/cart.py']),save=True))
    write(repo,event(1,lesson=entry['saved']))
    assert 'Private text' not in (repo/MEMORY).read_text('utf8')
    assert query(repo,task='P1')['total']==1 and query(repo,task='P2')['total']==0
    shutil.rmtree(repo/'.projectmap/private-sessions')
    assert query(repo,task='P1')['total']==1


def test_newer_results_supersede_old_and_evidence_is_pinned(repo):
    write(repo,event(1,kind='migration'))
    write(repo,observe(2))
    write(repo,observe(3,'BLOCKED'))
    assert query(repo)['items'][0]['proofs']['bench']['result']=='BLOCKED'
    assert query(repo,as_of='2026-01-02')['items'][0]['proofs']['bench']['result']=='PASS'
    with pytest.raises(ValueError):write(repo,dict(observe(4),report='.env'))
    with pytest.raises(ValueError):write(repo,dict(observe(4),result='UNKNOWN'))
    with pytest.raises(ValueError):write(repo,dict(observe(4),test='absent.py'))
    with pytest.raises(ValueError):write(repo,dict(observe(2),revision='old'))
    with pytest.raises(ValueError):query(repo,as_of='2026-01-99')
    with pytest.raises(ValueError):query(repo,'decision_history',subject='unknown')


def test_migration_gaps_survive_new_claims(repo):
    write(repo,event(1,kind='migration'))
    assert query(repo,'migration_status')['items'][0]['gaps']==['bench:NOT RUN','field:NOT RUN']
    write(repo,observe(2))
    write(repo,dict(observe(3,scope='field'),revision='different'))
    assert query(repo,'migration_status')['items'][0]['gaps']==['different_targets']
    (repo/'tests/test_cart.py').write_text('pass',encoding='utf8')
    assert query(repo)['items'][0]['gaps']==['bench:STALE','field:STALE','different_targets']


def test_lost_reviewer_does_not_silently_change_rules(repo):
    write(repo,event(1))
    write(repo,event(2,'accept'))
    workflow=repo/'.projectmap/workflow.json'
    data=json.loads(workflow.read_text('utf8'))
    data['memory_reviewers']=[]
    workflow.write_text(json.dumps(data),encoding='utf8')
    with pytest.raises(ValueError):policy(repo)


def test_other_writer_source_change_and_pagination(repo):
    path=repo/(MEMORY+'.lock')
    path.write_text('other writer',encoding='utf8')
    with pytest.raises(FileExistsError):write(repo,event(1))
    assert path.is_file()
    path.unlink()
    write(repo,event(1))
    write(repo,event(2,key='M2',kind='incident'))
    assert query(repo,limit=1)['next_offset']==1
    assert query(repo,limit=1,offset=1)['items'][0]['id']=='M1'
    (repo/'README.md').write_text('New source',encoding='utf8')
    with pytest.raises(ValueError):write(repo,event(3,'accept'))
    assert not query(repo)['items'][0]['source_current']


def test_read_requests_never_authorize_or_append(repo):
    g=Graph(repo,repo/'.projectmap/out/graph.json',lazy=True)
    for tool in ('decision_history','migration_status','project_memory'):
        with pytest.raises(ValueError):dispatch(tool,g,dict(action='accept'))
        with pytest.raises(ValueError):dispatch(tool,g,dict(task='P1'),save=True)
    assert not (repo/MEMORY).exists()


def test_incident_is_discoverable_across_tasks(repo):
    write(repo,event(1,kind='incident'))
    write(repo,event(2,key='S2',kind='decision'))
    got=query(repo,'known_incidents',task='OTHER',paths=['src/cart.py'])
    assert [item['id'] for item in got['memory']['items']]==['M1']
    assert got['proposals']==[]
    assert query(repo,'known_incidents',paths=['new.py'])['memory']['total']==0
    assert update(repo)==0
    assert query(repo,'impact_analysis',paths=['src/cart.py'])['memory']['total']==2
