"""Historical exports must respect the current access scope, including direct routes."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
import pytest
from projectmap.freshness import update
from projectmap.workflow import dispatch
from projectmap.mcp_server import Graph
from projectmap import worklog

TOOL=Path(__file__).resolve().parents[1]
SECRET='HISTORICAL_PRIVATE_845'
HIDDEN='docs/'+SECRET+'.md'
def call(root,name,save=False,**args):
    return json.loads(dispatch(name,Graph(root,root/'.projectmap/out/graph.json',lazy=True),args,save=save))

def cli(root,name,task):
    return subprocess.run([sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'call','--root',str(root),'--no-models',name,'--task',task],
                          capture_output=True,text=True,encoding='utf8',timeout=40)

def mcp(root,requests):
    packets=[dict(id=i+1,jsonrpc='2.0',method='tools/call',params=dict(name=name,arguments={'task':task}))
             for i,(name,task) in enumerate(requests)]
    p=subprocess.run([sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'mcp','--root',str(root),'--no-models'],
                     input='\n'.join(json.dumps(x) for x in packets)+'\n',capture_output=True,text=True,encoding='utf8',timeout=60)
    assert p.returncode==0,p.stderr
    replies=[json.loads(line) for line in p.stdout.splitlines() if line.strip()]
    return {r['id']:r['result'] for r in replies}

@pytest.fixture
def narrowed(tmp_path):
    p=shutil.copytree(TOOL/'examples/continuity',tmp_path/'scope')
    assert update(p)==0
    call(p,'task_prepare',True,task='PUBLIC',paths=['main.py'])
    call(p,'change_review',True,task='PUBLIC')
    call(p,'record_lesson',True,task='PUBLIC',summary='visible note',source='main.py',reason='visible reason')
    file=p/HIDDEN;file.parent.mkdir(exist_ok=True,parents=True);file.write_text(SECRET+' SOURCE BODY','utf8')
    assert update(p)==0
    call(p,'task_prepare',True,task='PRIVATE',paths=[HIDDEN])
    call(p,'change_review',True,task='PRIVATE')
    call(p,'agent_handoff',True,task='PRIVATE',paths=[HIDDEN],summary=SECRET+' HANDOFF',next='review private')
    call(p,'record_lesson',True,task='PRIVATE',paths=[HIDDEN],summary=SECRET+' PROPOSAL',source=HIDDEN,reason=SECRET+' REASON')
    # Proposal without a plan; source alone, and path alone, must independently trigger denial.
    call(p,'record_lesson',True,task='SOURCEONLY',summary=SECRET+' SOURCEONLY',source=HIDDEN,reason=SECRET+' REASON')
    call(p,'record_lesson',True,task='PATHONLY',paths=[HIDDEN],summary=SECRET+' PATHONLY',source='main.py',reason=SECRET+' REASON')
    assert not call(p,'task_complete',task='PRIVATE')['release_authorized']
    assert SECRET in json.dumps(call(p,'known_incidents',task='PRIVATE'))
    assert SECRET in json.dumps(call(p,'agent_handoff',task='PRIVATE'))
    (p/'.projectmap/config.yaml').write_text('ignore:\n  - '+HIDDEN+'\n','utf8')
    assert update(p)==0
    return p

def test_direct_cli_denies_historical_scope(narrowed):
    p=narrowed
    results={name:cli(p,name,'PRIVATE') for name in ('task_resume','task_complete','known_incidents','agent_handoff')}
    for name,r in results.items():
        assert r.returncode!=0 and SECRET not in r.stdout+r.stderr,(name,r.returncode,r.stdout,r.stderr)
    with pytest.raises(ValueError) as e:
        worklog.completion(p,'PRIVATE')
    assert SECRET not in str(e.value)
    for task in ('SOURCEONLY','PATHONLY'):
        r=cli(p,'known_incidents',task)
        assert r.returncode!=0 and SECRET not in r.stdout+r.stderr

def test_live_mcp_denies_historical_scope_and_keeps_public(narrowed):
    p=narrowed
    denied=[('task_resume','PRIVATE'),('task_complete','PRIVATE'),('known_incidents','PRIVATE'),
            ('agent_handoff','PRIVATE'),('known_incidents','SOURCEONLY'),('known_incidents','PATHONLY')]
    allowed=[('task_complete','PUBLIC'),('known_incidents','PUBLIC'),('task_resume','PUBLIC')]
    replies=mcp(p,denied+allowed)
    for i,req in enumerate(denied,1):
        content=json.dumps(replies[i])
        assert replies[i]['isError'] and SECRET not in content,(req,content)
    for i,req in enumerate(allowed,len(denied)+1):
        assert not replies[i]['isError'],(req,replies[i])
        assert SECRET not in json.dumps(replies[i])
    assert 'visible note' in json.dumps(replies[len(denied)+2])

def test_new_visible_task_does_not_inherit_excluded_history(narrowed):
    p=narrowed
    call(p,'task_prepare',True,task='NEW',paths=['main.py'])
    call(p,'change_review',True,task='NEW')
    assert not call(p,'task_complete',task='NEW')['release_authorized']
    call(p,'record_lesson',True,task='NEW',summary='fresh visible',source='main.py',reason='new scope')
    assert 'fresh visible' in json.dumps(call(p,'known_incidents',task='NEW'))
    assert not call(p,'agent_start',task='NEW')['release_authorized']
