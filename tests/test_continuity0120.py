"""Client-independent state and pure static behavior mapping."""
from pathlib import Path
import json
import shutil
import pytest
from projectmap import following,worklog,behavior
from projectmap.freshness import update,sha,verify,RECEIPT
from projectmap.workflow import dispatch
from projectmap.mcp_server import Graph
from projectmap.build import build_graph
from projectmap.config import load_config

TOOL=Path(__file__).resolve().parents[1]
INDEX='.projectmap/out/graph.json'

def call(root,name,save=False,**args):
    return json.loads(dispatch(name,Graph(root,root/INDEX,lazy=True),args,save=save))

def change(path,a,b):
    text=path.read_text('utf8')
    assert text.count(a)==1
    path.write_text(text.replace(a,b),'utf8',newline='')

def swap(root):
    a='app.include_router(pages.router)'
    b='app.include_router(data.router)'
    if (root/'main.py').read_text('utf8').index(b)<(root/'main.py').read_text('utf8').index(a):a,b=b,a
    change(root/'main.py',a+'\n'+b,b+'\n'+a)

def write(path,data):
    path.write_text(json.dumps(data),'utf8')

@pytest.fixture
def src(tmp_path):
    return shutil.copytree(TOOL/'examples/continuity',tmp_path/'two clients')

@pytest.fixture
def ready(src):
    assert update(src)==0
    return src

def test_first_visit_without_imports(src):
    (src/'unsafe.py').write_text('raise RuntimeError("never import")\n','utf8')
    start=call(src,'agent_start')
    assert start['continuation']['stage']=='no_index'
    assert {r['mode'] for r in start['commands'] if r.get('origin')=='argparse'}=={'api','check'}
    assert not (src/INDEX).exists()
    assert following.once(src)['behavior']['available'] is False
    assert not (src/INDEX).exists()

def test_order_and_guard(ready):
    r=call(ready,'behavior_map',mode='order',query='GET /books/42')
    assert r['total']==1 and not r['runtime_verified']
    assert [c['handler'] for c in r['items'][0]['candidates']]==['book_page','book_data']
    reject=call(ready,'behavior_map',mode='failures')['items'][0]['failures'][0]
    assert reject['status']==403 and reject['helper']['expression']=='book_id > 0'
    with pytest.raises(ValueError):call(ready,'behavior_map',mode='execute')
    change(ready/'main.py','app.include_router(data.router)','other = FastAPI()\nother.include_router(data.router)')
    graph=build_graph(ready,load_config(ready),history_limit=0)
    assert graph['behavior']['ordered_collisions']==[]

def test_contract_changes_and_rename(ready):
    old=json.loads((ready/INDEX).read_text('utf8'))
    diff=lambda:behavior.compare(old,build_graph(ready,load_config(ready),history_limit=0))
    change(ready/'pkg/data.py','def book_data','def renamed')
    assert diff()['changed']==0
    change(ready/'pkg/access.py','book_id > 0','book_id > 1')
    assert diff()['changes'][0]['kind']=='contract'
    change(ready/'pkg/data.py','code=403','code=404')
    assert diff()['changes'][0]['after'][0]['failures'][0][0]==404
    change(ready/'main.py','"api", "check"','"api", "worker", "check"')
    assert diff()['changes'][-1]['kind']=='entry_modes'

def test_disconnected_client_no_handoff(ready):
    call(ready,'task_prepare',True,task='S',paths=['main.py'])
    assert call(ready,'task_resume')['stage']=='plan_saved'
    before=[sha(ready/p) for p in (INDEX,RECEIPT)]
    swap(ready)
    start=call(ready,'agent_start')['continuation']
    assert start['task']=='S' and start['stage']=='changes_pending' and start['next_tool']=='change_review'
    assert start['checkpoint']['changes']['paths']=={'modified':['main.py']}
    assert 'handoff' not in start and start['baseline_available']
    w=following.once(ready)
    assert w['rebuilt'] and w['behavior']['changed']==1 and w['behavior']['examples'][0]['kind']=='registration_order'
    actual=call(ready,'behavior_map',mode='order',query='GET /books/42')
    assert actual['source']=='working' and actual['items'][0]['candidates'][0]['handler']=='book_data'
    assert not following.once(ready)['rebuilt']
    assert call(ready,'task_resume')['working']['status']=='current'
    assert [sha(ready/p) for p in (INDEX,RECEIPT)]==before
    rev=call(ready,'change_review',True,task='S')
    assert rev['regression']['behavior']['changed']==1 and rev['required']=={'rule/dispatch':'manual'}
    assert call(ready,'task_resume')['stage']=='review_saved'
    assert update(ready)==0
    resume=call(ready,'task_resume')
    assert resume['stage']=='checks_pending' and resume['working']['status']=='stale'
    assert resume['review']['checks']=={'rule/dispatch':'NOT RUN'}
    assert resume['plan']['changes']['paths']=={'modified':['main.py'],'map_refresh':['docs/PROJECT-MAP.md']}
    assert resume['checkpoint']['changes']['paths']=={'map_refresh':['docs/PROJECT-MAP.md']}
    assert resume['review']['behavior'][0]['after'][0]['handler']=='book_data'
    home=worklog.folder(ready,'S')
    log=home/'check.log'
    log.write_text('fixture only','utf8')
    write(home/'evidence.json',dict(schema=1,task='S',snapshot=rev['snapshot'],review_digest=rev['review_digest'],
          checks={'rule/dispatch':dict(kind='manual',observer='fixture',status='PASS',log=log.name,sha256=sha(log))}))
    result=call(ready,'task_resume')
    assert result['stage']=='ready_for_human_review' and not result['release_authorized']
    log.write_text('changed','utf8')
    assert call(ready,'task_resume')['review']['checks']['rule/dispatch']=='INVALID EVIDENCE'
    swap(ready)
    r=call(ready,'task_resume')
    assert 'different_sources' in r['review']['blockers'] and r['stage']=='baseline_changed'

@pytest.mark.parametrize('edit',['text','description'])
def test_manual_map_edits_survive_rebuild(ready,edit):
    call(ready,'task_prepare',True,task='S',paths=['main.py'])
    swap(ready)
    call(ready,'change_review',True,task='S')
    assert update(ready)==0
    call(ready,'agent_handoff',True,task='S',summary='order',next='check dispatch')
    before=call(ready,'task_resume')
    assert before['plan']['changes']['paths']['modified']==['main.py']
    assert before['handoff']['since']['paths']=={}
    path=ready/'docs/PROJECT-MAP.md'
    text=path.read_text('utf8')
    if edit=='text':
        text+='\nHuman comment\n'
    else:
        text=text.replace('⟨черновик⟩ статус 204','Human decision 204',1)
        assert 'Human decision' in text
    path.write_text(text,'utf8')
    for stage in range(2):
        if stage:assert update(ready)==0
        result=call(ready,'task_resume')
        assert result['plan']['changes']['paths']=={'modified':['docs/PROJECT-MAP.md','main.py']}
        assert result['handoff']['since']['paths']=={'modified':['docs/PROJECT-MAP.md']}

def test_separate_tasks_and_explicit_handoff(ready):
    call(ready,'agent_handoff',True,task='one',summary='local note',next='check order')
    assert call(ready,'task_resume')['stage']=='handoff_only'
    call(ready,'task_prepare',True,task='two',paths=['main.py'])
    start=call(ready,'agent_start')
    assert not start['last_handoff'] and start['continuation']['stage']=='choose_task'
    assert len(call(ready,'task_resume',offset=1,limit=1)['tasks'])==1
    assert 'local note' not in str(call(ready,'task_resume',task='two'))
    assert call(ready,'task_resume',task='unknown')['stage']=='unknown_task'
    swap(ready)
    assert call(ready,'task_resume',task='one')['handoff']['since']['paths']=={'modified':['main.py']}
    with pytest.raises(ValueError):call(ready,'task_resume',task='../one')
    with pytest.raises(ValueError):call(ready,'task_resume',True,task='one')

def test_broken_input_reference(ready):
    call(ready,'task_prepare',True,task='A',paths=['main.py'])
    ref=next((worklog.folder(ready,'A')/'inputs').glob('*.json'))
    write(ref,{})
    with pytest.raises(ValueError):call(ready,'task_resume')

def test_corrupt_working_and_concurrency(ready,monkeypatch):
    result=following.once(ready)
    (ready/result['html']).write_text('incomplete','utf8')
    assert call(ready,'task_resume')['working']['status']=='invalid'
    with following.exclusive(ready),pytest.raises(ValueError):
        following.once(ready)
    assert following.once(ready)['rebuilt'] and verify(ready)['ok']
    swap(ready)
    assert call(ready,'task_resume')['stage']=='unplanned_changes'
    with pytest.raises(ValueError):call(ready,'behavior_map',mode='order')
    from projectmap import export
    original=export.render_html
    def race(view):
        swap(ready)
        return original(view)
    monkeypatch.setattr(export,'render_html',race)
    with pytest.raises(ValueError):following.once(ready)
    assert verify(ready)['ok']

def test_observer_resumes_after_partial_config(ready,monkeypatch,capsys):
    path=ready/'.projectmap/config.yaml'
    assert not path.exists()
    before=sha(ready/INDEX)
    capsys.readouterr()
    path.write_text('title: [private-example,','utf8')
    writes=iter(['incomplete', 'title: Restored'])
    monkeypatch.setattr(following.time,'sleep',lambda delay:path.write_text(next(writes),'utf8'))
    assert following.watch(ready,1,3)==0
    captured=capsys.readouterr().out
    assert 'private-example' not in captured
    events=[json.loads(line) for line in captured.splitlines() if line.startswith('{')]
    assert [r['status'] for r in events]==['retry','retry','current']
    assert sha(ready/INDEX)==before and events[-1]['rebuilt']

def test_legacy_journal_and_seal(ready):
    call(ready,'task_prepare',True,task='S',paths=['main.py'])
    path=next(worklog.folder(ready,'S').glob('*_plan.json'))
    entry=worklog.read_entry(ready,path)
    entry.pop('inputs')
    index=ready/INDEX
    graph=json.loads(index.read_text('utf8'))
    graph['source']['version']='0.11.0'
    graph.pop('behavior')
    write(index,graph)
    entry['data']['graph_sha256']=sha(index)
    write(path,dict(entry,checksum=worklog.digest(entry)))
    seal=json.loads((ready/RECEIPT).read_text('utf8'))
    seal['version']='0.11.0'
    seal['artifacts'][INDEX]=sha(index)
    write(ready/RECEIPT,seal)
    swap(ready)
    r=call(ready,'task_resume')
    assert r['stage']=='changes_pending' and r['checkpoint']['changes'] is None
    review=call(ready,'change_review',True,task='S')
    assert 'behavior_unavailable' in review['regression']['warnings']
    seal['metadata']={}
    write(ready/RECEIPT,seal)
    with pytest.raises(ValueError):call(ready,'change_review',True,task='S')
