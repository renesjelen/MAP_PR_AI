from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from projectmap import mcp_server,worklog
from projectmap.workflow import dispatch,policy
from projectmap.portable import configure
from projectmap.freshness import WORKFLOW,update,verify,sha

TOOL=Path(__file__).resolve().parents[1]


def write(file,data):
    file.parent.mkdir(parents=True,exist_ok=True)
    file.write_text(data if isinstance(data,str) else json.dumps(data),encoding='utf8')
    return file


def graph(root):
    return mcp_server.Graph(root,root/'.projectmap/out/graph.json',lazy=True)


def call(g,tool,save=False,**args):
    return json.loads(dispatch(tool,g,args,save=save))


@pytest.fixture
def ready(tmp_path):
    root=tmp_path/'Корзина'
    shutil.copytree(TOOL/'examples/onboarding',root)
    assert update(root)==0
    return graph(root)


def test_empty_and_untrusted_repository(tmp_path):
    g=graph(tmp_path)
    write(tmp_path/'package.json',{'scripts':{'test':'echo bad > marker','secret':'demo','dev':'run'}})
    write(tmp_path/'engine/Cargo.toml','[package]\nname="engine"')
    write(tmp_path/'src/main.rs','fn main(){}')
    write(tmp_path/'src/AGENTS.md','only for src')
    write(tmp_path/'AGENTS.md','root')
    write(tmp_path/'.env','MY_TOKEN=private_token')
    r=call(g,'agent_start',paths=['src/main.rs'])
    assert not g.path.exists() and r['health']['status']=='not_indexed'
    assert r['overview']['read_first']==['AGENTS.md','src/AGENTS.md']
    assert r['overview']['entrypoint_candidates']==['src/main.rs']
    assert 'private_token' not in str(r) and 'echo bad' not in str(r)
    assert {c['command'] for c in r['commands']}=={'npm run dev','npm run test','cargo check','cargo test'}
    assert not any(c['verified'] for c in r['commands']) and not (tmp_path/'marker').exists()
    assert call(g,'project_environment')['languages']['rust']==1
    assert len(call(g,'project_commands')['commands'])==4
    with pytest.raises(ValueError):
        call(g,'task_prepare')


def test_scope_and_changes(ready):
    g=ready
    start=call(g,'agent_start')
    assert start['health']['ok'] and 'money' in start['required_rules']
    assert start['commands'][0]['origin']=='declared' and not start['commands'][0]['verified']
    assert call(g,'project_overview')['entrypoints']['total']=='src/cart.py'
    r=call(g,'known_incidents',queries=['total'])
    assert 'empty-order' in r['incidents']
    r=call(g,'applicable_rules',paths=['docs/future.md'])
    assert list(r['rules'])==['review']
    write(g.root/'src/cart.py','def total(prices): return sum(prices)')
    assert call(g,'project_health')['status']=='changed'
    assert 'money' in call(g,'applicable_rules',paths=['docs/future.md'])['rules']
    with pytest.raises(ValueError):
        call(g,'task_prepare',True,task='bad')


def test_complete_real_changes_and_evidence(ready):
    g=ready
    args={'task':'TASK-7'}
    call(g,'task_prepare',True,queries=['total'],**args)
    with pytest.raises(ValueError):
        call(g,'task_prepare',True,**args)
    write(g.root/'src/cart.py','def total(prices): return sum(prices)')
    review=call(g,'change_review',True,**args)
    assert review['required']=={'rule/empty':'auto','rule/receipt':'manual'}
    assert not review['outside_plan'] and 'src/cart.py::total' in review['regression']['symbols']['modified']
    incomplete=call(g,'task_complete',**args)
    assert 'map_not_verified' in incomplete['blockers']
    assert update(g.root)==0
    home=worklog.folder(g.root,args['task'])
    proof=dict(schema=1,task=args['task'],review_digest=review['review_digest'],snapshot=review['snapshot'],checks={})
    log=write(home/'suite.log','synthetic evidence for fixture')
    for key,kind in review['required'].items():
        proof['checks'][key]=dict(kind=kind,status='PASS',log=log.name,sha256=sha(log))
    write(home/'evidence.json',proof)
    assert call(g,'task_complete',**args)['blockers']==['rule/receipt']
    proof['checks']['rule/receipt']['observer']='fixture'
    write(home/'evidence.json',proof)
    done=call(g,'task_complete',**args)
    assert done['evidence_recorded'] and done['result']=='ready_for_human_review'
    assert not done['commands_executed'] and not done['release_authorized']
    write(log,'changed')
    assert not call(g,'task_complete',**args)['evidence_recorded']
    write(g.root/'src/cart.py','def total(prices): return -1')
    assert 'different_sources' in call(g,'task_complete',**args)['blockers']


def test_reindex_before_review_and_missing_plan(ready):
    g=ready
    with pytest.raises(ValueError):
        call(g,'change_review',True,task='none')
    call(g,'task_prepare',True,task='T',paths=['src/cart.py'])
    write(g.root/'src/cart.py','def total(prices): return 1')
    assert update(g.root)==0
    with pytest.raises(ValueError):
        call(g,'change_review',True,task='T')
    r=call(g,'task_complete',task='none')
    assert 'missing_plan' in r['blockers'] and 'missing_review' in r['blockers']


def test_lesson_is_proposal_and_handoff_survives_reload(ready):
    g=ready
    f=g.root/WORKFLOW
    old=sha(f)
    lesson=call(g,'record_lesson',True,task='one',summary='verify startup',source='README.md',reason='first run')
    assert lesson['status']=='proposed' and not lesson['enforced'] and sha(f)==old
    assert not any('verify startup' in str(v) for v in call(g,'applicable_rules')['rules'].values())
    assert call(g,'known_incidents',task='one')['proposals'][0]['status']=='proposed'
    assert not call(g,'known_incidents',task='two')['proposals']
    reply=call(g,'agent_handoff',True,task='one',summary='tested',next='repeat on clean machine')
    fresh=graph(g.root)
    assert call(fresh,'agent_start')['last_handoff']['data']['next']=='repeat on clean machine'
    assert call(fresh,'agent_handoff',task='two')['handoff'] is None
    assert verify(g.root)['ok']
    p=g.root/reply['saved']
    write(p,p.read_text('utf8').replace('tested','untested'))
    with pytest.raises(ValueError):
        call(fresh,'agent_handoff',task='one')


def test_retired_rules_unknown_cause_and_stale_metadata(ready):
    g=ready
    d=policy(g.root)
    d['rules']['money']['status']='retired'
    d['rules']['review']['status']='proposed'
    d['incidents']['empty-order'].update(status='open',cause=None)
    write(g.root/WORKFLOW,d)
    assert not verify(g.root)['ok']
    with pytest.raises(ValueError):
        call(g,'task_prepare')
    assert update(g.root)==0
    r=call(g,'task_prepare',paths=['src/cart.py'])
    assert not r['rules'] and r['incidents']['empty-order']['cause'] is None


def test_reject_bad_policy_and_source(ready):
    g=ready
    d=policy(g.root)
    for change in (dict(paths=[]),dict(checks=['absent']),dict(status='other'),dict(checks=[]),
                   dict(source='../README.md'),dict(source='.env'),dict(source='.projectmap/out/graph.json')):
        tmp=deepcopy(d)
        tmp['rules']['money'].update(change)
        write(g.root/WORKFLOW,tmp)
        with pytest.raises(ValueError):
            policy(g.root)
        assert not verify(g.root)['ok']


@pytest.mark.parametrize('bad',['../x','.','a/b','a:b','a\\b','con'])
def test_private_storage_paths(tmp_path,bad):
    with pytest.raises(ValueError):
        call(graph(tmp_path),'agent_handoff',True,task=bad,summary='change',next='read')


def test_mcp_no_writes_without_graph(tmp_path,monkeypatch):
    for attr in ('SERVER_NAME','TOOLS','HANDLERS','INSTRUCTIONS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    g=graph(tmp_path)
    configure(tmp_path,None)
    server=configure(tmp_path,None)
    assert len([s for s in server.tool_schemas() if s['name']=='agent_start'])==1
    def ask(name,**args):
        data=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name=name,arguments=args))
        return server.handle(data,g)['result']
    assert not ask('agent_start')['isError']
    # The locked MCP schema rejects the forbidden save argument before dispatch.
    denied=server.handle(dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name='agent_handoff',arguments=dict(summary='x',next='y',task='T',save=True))),g)
    assert denied['error']['code']==-32602
    assert not g.path.exists() and not (tmp_path/'.projectmap').exists()


def test_compact_is_a_view_and_impact_is_grouped(ready):
    g=ready
    reply=call(g,'task_prepare',True,task='S',compact=True,queries=['total'])
    assert 'impact' not in reply['regression'] and 'rule/empty' in reply['required']
    assert worklog.latest(g.root,'S','plan')['data']['regression']['impact']
    write(g.root/'docs/new.md','text')
    summary=call(g,'impact_analysis',queries=['total'])
    assert 'src/cart.py' in summary['components']['Расчёт']['direct']
    assert 'money' in summary['rules']
    r=call(g,'change_review',True,task='S',compact=True)
    assert r['outside_plan']==['docs/new.md'] and r['required']==reply['required']


def test_unrelated_task_cannot_reuse_proof(ready):
    g=ready
    call(g,'task_prepare',True,task='AAA',queries=['total'])
    review=call(g,'change_review',True,task='AAA')
    proof={'schema':1,'task':'BBB','snapshot':review['snapshot'],'review_digest':review['review_digest'],'checks':{}}
    write(worklog.folder(g.root,'AAA')/'evidence.json',proof)
    assert 'evidence_mismatch' in call(g,'task_complete',task='AAA')['blockers']
    proof['task']='AAA'
    proof['checks']={'rule/receipt':dict(kind='manual',status='PASS',observer='fixture',log='../other.log',sha256='0'*64),
                     'rule/empty':dict(kind='auto',status='FAIL')}
    write(worklog.folder(g.root,'AAA')/'evidence.json',proof)
    result=call(g,'task_complete',task='AAA')
    assert result['statuses']=={'rule/empty':'FAIL','rule/receipt':'INVALID EVIDENCE'}
    assert not result['evidence_recorded']


def test_cli_and_mcp_plan(ready):
    g=ready
    def cli(*args):
        return subprocess.run([sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'call','--root',str(g.root),
                               *args],capture_output=True,encoding='utf8',timeout=50)
    assert json.loads(cli('agent_start').stdout)==call(g,'agent_start')
    r=cli('task_prepare','--queries','total','--task','one','--save')
    assert r.returncode==0,r.stderr
    assert (g.root/json.loads(r.stdout)['saved']).is_file()
    assert cli('stats','--save').returncode!=0
