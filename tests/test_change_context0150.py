"""Offline regression for a new client with no conversation or handoff."""
import json
from pathlib import Path
import shutil

import pytest

from projectmap import following,memory,processes,worklog
from projectmap.freshness import update,sha
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch


def call(root,name='change_context',save=False,**args):
    graph=Graph(root,root/'.projectmap/out/graph.json',lazy=True)
    return json.loads(dispatch(name,graph,args,save=save))


def write(p,data):
    p.write_text(json.dumps(data),'utf8')


def fixture_event(root,name,kind,actions):
    # Disposable test workspace only. Production memory decisions still need confirmation.
    for action in ['propose',*actions]:
        row=dict(id=name,action=action,actor='test reviewer',at='2026-12-29T00:00:00Z',reason='fixture')
        if action=='propose':
            row.update(kind=kind,paths=['service.py'],source='record.md',summary='LOCAL_ONLY_'+name)
            if kind=='rule':row.update(checks=['repeat'],retire_when='service replaced')
        memory.append(root,row,memory.preview(root,row)['digest'],confirm=lambda _:True)


@pytest.fixture
def saved(tmp_path):
    root=tmp_path
    (root/'.projectmap').mkdir()
    (root/'.projectmap/config.yaml').write_text('ignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n','utf8')
    for f,src in {'service.py':'def purge(): pass\n','list.html':'<p>List</p>','record.md':'Source',
                  'elsewhere.py':'x=0\n','DECISIONS.md':'## Retry\nUse `service.py` after commit.\n## Other\nUse `pkg/service.py` only.\n'}.items():
        (root/f).write_text(src,'utf8')
    incident=dict(source='record.md',status='fixed',summary='Files remained',fix='Retry',
                  regression='Simulate partial failure',paths=['service.py'],checks=['inspect'])
    write(root/'.projectmap/workflow.json',dict(schema=1,memory_reviewers=['test reviewer'],
          incidents={'partial':incident},checks={'repeat':dict(kind='manual',title='Repeat action'),
                                                 'inspect':dict(kind='auto',title='Inspect storage')}))
    fixture_event(root,'keep','decision',['accept'])
    fixture_event(root,'again','rule',['accept'])
    fixture_event(root,'old','rule',['accept','retire'])
    fixture_event(root,'idea','incident',[])
    assert update(root)==0
    plan=call(root,'task_prepare',True,task='UI',paths=['list.html'])
    assert not plan['required']
    return root


def edit(root):
    (root/'service.py').write_text('def purge(): return 1\n','utf8')


def test_real_paths_and_new_client(saved):
    assert not call(saved)['reminders']['total']
    edit(saved)
    start=call(saved,'agent_start')
    assert set(start['required_rules'])=={'memory/again'}
    ctx=start['continuation']['change_context']
    assert ctx['edits']['items']==ctx['outside_plan']['items']==['service.py']
    assert ctx['basis']=='plan' and ctx['pending']==1 and not ctx['tests_executed']
    assert ctx['by_kind']=={'rule':1,'incident':1,'decision':2}
    assert {r['id'] for r in ctx['reminders']['items']}=={'keep','again','partial','DECISIONS.md#1'}
    assert {r['id'] for r in ctx['reminders']['items'] if r['enforced']}=={'again'}
    assert [(r['id'],r['status']) for r in ctx['checks']['items']]==[('rule/repeat','NOT RUN'),('rule/inspect','ADVISORY')]
    assert call(saved,limit=1)['reminders']['next_offset']==1
    assert call(saved,offset=1,limit=2)['reminders']['items']==ctx['reminders']['items'][1:3]
    assert call(saved,'impact_analysis')['change_context']['by_kind']==ctx['by_kind']
    observer=following.once(saved)
    assert observer['change_summary']['by_kind']==ctx['by_kind']
    assert call(saved,'task_resume')['change_context']==ctx
    for p in (saved/'.projectmap/out/working').glob('*'):
        if p.is_file():assert b'LOCAL_ONLY_' not in p.read_bytes()
    assert not following.once(saved)['rebuilt']


def test_unrelated_deleted_and_long_scope(saved):
    (saved/'elsewhere.py').write_text('x=1','utf8')
    ctx=call(saved)
    assert not ctx['reminders']['items'] and not ctx['checks']['total']
    for i in range(25):(saved/f'a{i}.py').write_text('x=1','utf8')
    edit(saved)
    assert call(saved,'task_resume')['plan']['changes']['counts']['added']==25
    assert call(saved,limit=1)['reminders']['total']==4
    (saved/'service.py').unlink()
    assert call(saved)['pending']==1
    assert call(saved,'task_resume')['plan']['changes']['paths']['removed']==['service.py']


def test_saved_obligation_survives_revert_and_new_review(saved):
    edit(saved)
    review=call(saved,'change_review',True,task='UI')
    assert review['required']=={'rule/repeat':'manual'} and review['outside_plan']==['service.py']
    (saved/'service.py').write_text('def purge(): pass\n','utf8')
    (saved/'elsewhere.py').write_text('x=1','utf8')
    assert call(saved)['pending']==1
    second=call(saved,'change_review',True,task='UI')
    assert second['required']==review['required']
    ctx=call(saved)
    assert not ctx['reminders']['total'] and ctx['pending']==1
    assert not ctx['checks']['items'][0]['linked']


def test_evidence_after_update_and_further_change(saved):
    edit(saved)
    rev=call(saved,'change_review',True,task='UI')
    assert update(saved)==0
    assert call(saved)['pending']==1 and call(saved)['edits']['items']==['service.py']
    home=worklog.folder(saved,'UI')
    log=home/'check.log'
    log.write_text('fixture only','utf8')
    proof=dict(status='PASS',kind='manual',log='check.log',sha256=sha(log),observer='fixture')
    write(home/'evidence.json',dict(schema=1,task='UI',snapshot=rev['snapshot'],
          review_digest=rev['review_digest'],checks={'rule/repeat':proof}))
    assert call(saved)['pending']==0 and call(saved)['checks']['items'][0]['status']=='PASS'
    log.write_text('different','utf8')
    assert call(saved)['checks']['items'][0]['status']=='INVALID EVIDENCE'
    log.write_text('fixture only','utf8')
    (saved/'service.py').write_text('def purge(): return 2\n','utf8')
    assert call(saved)['checks']['items'][0]['status']=='NOT RUN'


def test_task_selection_source_and_tamper(saved):
    call(saved,'task_prepare',True,task='B',paths=['service.py'])
    edit(saved)
    assert call(saved)['stage']=='choose_task' and 'reminders' not in call(saved)
    assert call(saved,task='UI')['outside_plan']['total']==1
    assert call(saved,task='B')['outside_plan']['total']==0
    (saved/'record.md').write_text('Edited','utf8')
    row=next(i for i in call(saved,task='UI')['reminders']['items'] if i['id']=='keep')
    assert not row['source_current'] and 'source_changed' in row['gaps']
    p=saved/'.projectmap/memory.json'
    p.write_text(p.read_text('utf8').replace('LOCAL_ONLY_keep','changed'),'utf8')
    with pytest.raises(ValueError):call(saved,task='UI')


def test_registration_vs_file_and_no_line_number_diff(tmp_path):
    root=shutil.copytree(Path(__file__).resolve().parents[1]/'examples/continuity',tmp_path/'app')
    main=root/'main.py'
    main.write_text(main.read_text('utf8')+'\n@app.get("/health")\ndef health(): return True\n','utf8')
    assert update(root)==0
    graph=json.loads((root/'.projectmap/out/graph.json').read_text('utf8'))
    for p in (root/'pkg').glob('*.py'):
        p.write_text('\n'+p.read_text('utf8'),'utf8')
    main.write_text('\n'+main.read_text('utf8'),'utf8')
    result=following.once(root)['processes']
    assert result['total']==result['file_candidates']==4 and not result['static_changes']
    a,b='app.include_router(pages.router)','app.include_router(data.router)'
    main.write_text(main.read_text('utf8').replace(a+'\n'+b,b+'\n'+a),'utf8')
    diff=following.once(root)['processes']
    assert diff['static_changes']==2 and diff['file_candidates']==2
    assert {x['handler'] for x in diff['items'] if not x['differences']}=={'health','remove_book'}
    for row in diff['items'][:2]:
        assert row['differences']==['registration_order']
        assert row['order']['before'][0]['position']!=row['order']['after'][0]['position']
    missing=processes.review({},graph,{'main.py'})
    assert not missing['baseline_available'] and not missing['static_changes']
    assert all(not x['added_patterns'] for x in missing['items'])
    bad=processes.review(graph,dict(graph,behavior=dict(graph['behavior'],routes=[],unparsed=['main.py'])),{'main.py'})
    assert bad['total']==3 and not bad['static_changes'] and all(i['unparsed'] for i in bad['items'])


def test_user_change_to_map_invalidates_manual_evidence(tmp_path):
    root=shutil.copytree(Path(__file__).resolve().parents[1]/'examples/continuity',tmp_path/'app')
    assert update(root)==0
    call(root,'task_prepare',True,task='S',paths=['main.py'])
    rev=call(root,'change_review',True,task='S')
    home=worklog.folder(root,'S')
    log=home/'check.log'
    log.write_text('fixture only','utf8')
    proof=dict(status='PASS',kind='manual',log='check.log',sha256=sha(log),observer='fixture')
    write(home/'evidence.json',dict(schema=1,task='S',snapshot=rev['snapshot'],
          review_digest=rev['review_digest'],checks={'rule/dispatch':proof}))
    assert call(root)['pending']==0
    doc=root/'docs/PROJECT-MAP.md'
    doc.write_text(doc.read_text('utf8')+'\nA new human decision.\n','utf8')
    assert update(root)==0
    assert call(root)['pending']==1 and call(root)['checks']['items'][0]['status']=='NOT RUN'


def test_long_document_reference_is_local_and_advisory():
    from projectmap.knowledge import _notes
    text="""## Previous
Reference to `src/logic.py`
## Group
### Why
First sentence.
Another paragraph.
Relevant `./src/logic.py`
### Next
~~~python
text = '`src/logic.py`'
~~~
See `logic.py` or `pkg/src/logic.py`.
"""
    initial=_notes(text,'DECISIONS.md','decisions')
    assert len(initial)==2 and all('references' not in n for n in initial)
    related=_notes(text,'DECISIONS.md','decisions',reference_paths={'src/logic.py'})
    assert [(n['type'],n['line'],n['references']) for n in related]==[
        ('document_section',1,{'src/logic.py':2}),('decision',4,{'src/logic.py':7})]
    assert not any(n['enforced'] for n in related)


def test_native_hook_delegates_to_pinned_interpreter(tmp_path,monkeypatch):
    import subprocess,sys
    from projectmap import hooks
    target=tmp_path/'space and кириллица'
    monkeypatch.setattr(hooks,'_windows_launcher',lambda:True)
    code=hooks._script('commit-msg',target)
    assert code.startswith('#!/usr/bin/python.exe\n')
    assert hooks._script('commit-msg',target,chain=True).startswith('#!/bin/sh\n')
    monkeypatch.setattr(sys,'argv',['commit-msg','message file'])
    seen=[]
    def fake(args,env):
        seen.extend(args)
        return 17
    monkeypatch.setattr(subprocess,'call',fake)
    with pytest.raises(SystemExit) as exc:exec(compile(code,'test-hook','exec'),{})
    assert exc.value.code==17 and Path(seen[0])==Path(sys.executable)
    assert seen[-4:]==['commit-msg','message file','--root',str(target.resolve())]
    monkeypatch.setattr(hooks,'_windows_launcher',lambda:False)
    assert hooks._script('pre-commit',target).startswith('#!/bin/sh\n')
