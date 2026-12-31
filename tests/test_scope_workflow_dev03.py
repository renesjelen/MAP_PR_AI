"""Stage2 predeclared isolated scoped structured workflow controls."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
import pytest
from projectmap.freshness import update,verify,sha
from projectmap.config import DEFAULT_GRAPH
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch
from projectmap.scope_workflow import STORE

TARGET='app/service.py';EXTRA='app/other.py';TEST='tests/test_service.py';SECRET='internal/closed.py'
SOURCE='docs/intent.md';DECL='docs/workflow-proof.json';HIDDEN_SOURCE='docs/closed-intent.md';HIDDEN_DECL='docs/closed-workflow.json'
GOAL='Current scoped goal Q891';RULE='Current scoped constraint Q892';DECISION='Current scoped decision Q893'
PRIVATE='Denied prior goal Q894';DRAFT='Unproved handoff prose Q895';TASK='structured-task'


def put(root,path,text):
    p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf8');return p


def claim(id,kind,source,line,text,paths,checks=None,required=False):
    return dict(id=id,kind=kind,source=source,line=line,text_sha256=hashlib.sha256(text.encode()).hexdigest(),
                paths=paths,checks=checks or [],required=required)


def declaration(root,path,records):put(root,path,json.dumps(dict(schema=1,records=records)))


def profiles(root):
    pins={p:sha(root/p) for p in (TARGET,EXTRA,TEST,SOURCE,DECL,SECRET,HIDDEN_SOURCE,HIDDEN_DECL)}
    journey=dict(title='allowed calculation',steps=[TARGET+'::calculate'],tests=[TEST],states=['ready'],invariants=['declared'],
                 contract=dict(input='number',output='number',error='refused'))
    common=dict(version='one',journeys={'J1':journey},mandatory_journeys=['J1'],checks={'C1':{'entrypoint':'pytest',
        'test':TEST,'journeys':['J1'],'required':True,'nodeid':TEST+'::test_calc'}})
    return {'wide':dict(common,pins=pins,workflow_sources=[DECL,HIDDEN_DECL]),'limited':dict(common,pins={p:v for p,v in pins.items()
            if p not in (SECRET,HIDDEN_SOURCE,HIDDEN_DECL)},workflow_sources=[DECL])}


def manifest(root,active,p):put(root,'.projectmap/release.json',json.dumps({'schema':1,'active':active,'profiles':p}))


def fixture(tmp_path):
    root=tmp_path/'workspace';root.mkdir()
    put(root,TARGET,'def calculate(x):\n    return x+1\n');put(root,EXTRA,'def extra():\n    return 1\n')
    put(root,TEST,'from app.service import calculate\ndef test_calc():\n    assert calculate(1)==2\n')
    put(root,SECRET,'def closed():\n    return 8\n')
    put(root,SOURCE,'\n'.join([GOAL,RULE,DECISION])+'\n');put(root,HIDDEN_SOURCE,PRIVATE+'\n')
    declaration(root,DECL,[claim('goal1','goal',SOURCE,1,GOAL,[SOURCE,TARGET]),claim('rule1','constraint',SOURCE,2,RULE,[SOURCE,TARGET],['C1'],True),
                            claim('decision1','decision',SOURCE,3,DECISION,[SOURCE,TARGET])])
    declaration(root,HIDDEN_DECL,[claim('hiddenGoal','goal',HIDDEN_SOURCE,1,PRIVATE,[HIDDEN_SOURCE,SECRET])])
    return root


def call(root,name,args=None,save=False,g=None):
    return json.loads(dispatch(name,g or Graph(root,root/DEFAULT_GRAPH,lazy=True),args or {},save=save))


def test_scoped_plan_review_repin_handoff_without_prose_approval(tmp_path):
    root=fixture(tmp_path);p=profiles(root);manifest(root,'limited',p);assert update(root)==0
    start=call(root,'agent_start');wire=json.dumps(start)
    assert GOAL in wire and RULE in wire and DECISION in wire and PRIVATE not in wire
    assert start['goals'][0]['source_proof']['source_sha256']==sha(root/SOURCE)
    plan=call(root,'task_prepare',{'task':TASK,'paths':[TARGET]},save=True)
    assert plan['saved_record'] and 'case/C1' in plan['required'] and plan['checks'][0]['status']=='UNKNOWN'
    assert plan['proof_basis']['source_relation']=='CURRENT_PINNED'
    put(root,EXTRA,'def extra():\n    return 2\n')
    review=call(root,'change_review',{'task':TASK},save=True)
    assert review['outside_plan']==[EXTRA] and review['scope_review']=='required'
    assert review['source_relation']=='WORKING_UNVERIFIED'
    blocked=call(root,'task_complete',{'task':TASK});assert not blocked['ready_for_review']
    reviewed=call(root,'change_review',{'task':TASK,'scope_decisions':{EXTRA:'include: '+DRAFT}},save=True)
    assert reviewed['scope_review']=='recorded' and DRAFT not in json.dumps(reviewed)
    handoff=call(root,'agent_handoff',{'task':TASK,'summary':DRAFT,'next':DRAFT},save=True)
    assert handoff['handoff']['record_id'] and DRAFT not in json.dumps(handoff)
    resumed=call(root,'agent_start');assert resumed['task']==TASK and resumed['continuation']['handoff']['unreviewed_prose_withheld']
    private=list((root/STORE).rglob('*.json'));assert any(DRAFT in f.read_text('utf8') for f in private)
    # Explicit same-path repin retains task/obligations and revalidates exact
    # reviewed working snapshot; no old proof upgraded merely by graph rebuild.
    p=profiles(root);p['limited']['version']='two';manifest(root,'limited',p);assert update(root)==0
    fresh=call(root,'task_resume',{'task':TASK});assert fresh['review']['source_relation']=='REVERIFIED_CURRENT'
    assert fresh['stage']=='verify' and fresh['handoff']['source_relation']=='REVERIFIED_CURRENT'
    complete=call(root,'task_complete',{'task':TASK});assert not complete['ready_for_review'] and not complete['accepted']
    assert any(r['id']=='case/C1' and r['status']=='UNKNOWN' for r in complete['checks'])


def test_narrow_scope_never_opens_prior_task_or_source(tmp_path,monkeypatch):
    root=fixture(tmp_path);p=profiles(root);manifest(root,'wide',p);assert update(root)==0
    assert PRIVATE in json.dumps(call(root,'agent_start'))
    call(root,'task_prepare',{'task':'wide-task','paths':[SECRET]},save=True)
    call(root,'agent_handoff',{'task':'wide-task','summary':PRIVATE,'next':PRIVATE},save=True)
    old=Graph(root,root/DEFAULT_GRAPH);old.scope_stamp()
    manifest(root,'limited',p)
    with pytest.raises(ValueError):call(root,'task_resume',{'task':'wide-task'},g=old)
    base=Path.open;denied={root/SECRET,root/HIDDEN_SOURCE,root/HIDDEN_DECL};opened=[]
    def monitor(self,*a,**kw):
        if self in denied:opened.append(str(self));raise AssertionError('Denied exact input opened')
        return base(self,*a,**kw)
    monkeypatch.setattr(Path,'open',monitor);assert update(root)==0
    for name,args in [('agent_start',{}),('task_resume',{'task':'wide-task'}),('change_context',{'task':'wide-task'}),('project_memory',{})]:
        result=json.dumps(call(root,name,args));assert PRIVATE not in result and SECRET not in result and 'wide-task' not in result
    assert not opened
    with pytest.raises(ValueError):call(root,'task_prepare',{'task':TASK,'paths':[SECRET]},save=True)
    monkeypatch.setattr(Path,'open',base)
    manifest(root,'wide',p);assert update(root)==0
    resumed=call(root,'task_resume',{'task':'wide-task'})
    assert resumed['handoff']['unreviewed_prose_withheld'] and SECRET in json.dumps(resumed) and PRIVATE not in json.dumps(resumed)


def test_forged_scoped_event_rejected_and_no_global_fallback(tmp_path):
    root=fixture(tmp_path);manifest(root,'limited',profiles(root));assert update(root)==0
    call(root,'task_prepare',{'task':TASK,'paths':[TARGET]},save=True)
    event=next((root/STORE).rglob('*.json'));raw=event.read_text('utf8')
    event.write_text(raw.replace(TARGET,SECRET),encoding='utf8')
    with pytest.raises(ValueError):call(root,'task_resume',{'task':TASK})
    assert SECRET in event.read_text('utf8') # no overwrite or "repair"


def test_unpinned_workflow_claim_denied_without_source_open(tmp_path,monkeypatch):
    root=fixture(tmp_path)
    declaration(root,DECL,[claim('bad','goal',HIDDEN_SOURCE,1,PRIVATE,[HIDDEN_SOURCE,SECRET])])
    manifest(root,'limited',profiles(root));assert update(root)==0
    base=Path.open;opened=[]
    def monitor(self,*a,**kw):
        if self==root/HIDDEN_SOURCE:opened.append(str(self));raise AssertionError('Inactive source opened')
        return base(self,*a,**kw)
    monkeypatch.setattr(Path,'open',monitor)
    with pytest.raises(ValueError,match='Scoped workflow source proof invalid or stale'):call(root,'agent_start')
    assert not opened


def test_real_legacy_modern_and_direct_scope_handoff(tmp_path):
    root=fixture(tmp_path);manifest(root,'limited',profiles(root));assert update(root)==0
    call(root,'task_prepare',{'task':TASK,'paths':[TARGET]},save=True)
    call(root,'agent_handoff',{'task':TASK,'summary':DRAFT},save=True)
    tool=Path(__file__).resolve().parents[1]/'map.py';base=[sys.executable,'-B','-X','utf8',str(tool)]
    direct=subprocess.run(base+['call','--root',str(root),'agent_start','--task',TASK],capture_output=True,text=True,encoding='utf8',env=os.environ.copy(),timeout=30)
    assert direct.returncode==0,(direct.stdout,direct.stderr)
    assert GOAL in direct.stdout and DRAFT not in direct.stdout and PRIVATE not in direct.stdout
    requests=[]
    for i,modern in enumerate((False,True)):
        params={'name':'task_resume','arguments':{'task':TASK}}
        if modern:params['_meta']={'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{}}
        requests.append(json.dumps(dict(jsonrpc='2.0',id=i,method='tools/call',params=params)))
    out=subprocess.run(base+['mcp','--root',str(root)],input='\n'.join(requests)+'\n',capture_output=True,text=True,encoding='utf8',env=os.environ.copy(),timeout=30)
    assert out.returncode==0,(out.stdout,out.stderr)
    results=[json.loads(line)['result'] for line in out.stdout.splitlines()]
    assert len(results)==2 and all(r['isError'] is False for r in results)
    assert all('handoff' in json.dumps(r) and DRAFT not in json.dumps(r) and PRIVATE not in json.dumps(r) for r in results)


def test_exact_actual_check_outcomes_remain_separate_from_acceptance(tmp_path,capsys):
    external=os.getenv('PROJECTMAP_ACTUAL_COVERAGE_DIRECTORY')
    if not external:pytest.skip('explicit pinned actual input not provided')
    from projectmap import coverage_ledger as ledger
    from projectmap.cli import main
    from test_coverage_ledger import initialize,write,git
    external=Path(external);f=external/'normalized-actual/imported.json';m=external/'normalized-actual/normalized-manifest.json'
    assert sha(f)=='439e9cdf7b96cabb71a6c869cb52832a47a05c29bd327544f6f591a761375f85'
    data=json.loads(f.read_bytes());pins=json.loads(m.read_bytes())['source_files'];root=tmp_path/'work';initialize(root)
    for path,pin in pins.items():
        raw=(external/'source-copy'/path).read_bytes();assert ledger.sha(raw)==pin;write(root,path,raw)
    git(root,'add','-f','--',*pins,'.gitignore');git(root,'commit','-m','captured source copy')
    checks={}
    for expected in ('PASS','FAIL','SKIP'):
        node=next(k for k,v in data['test_reports'].items() if ledger.report_outcome(v)==expected and '[' not in k)
        checks[expected]={'entrypoint':'pytest','test':ledger.node_path(node),'nodeid':node,'journeys':[],'required':True}
    manifest(root,'limited',{'limited':{'version':'one','pins':pins,'checks':checks}});assert update(root)==0;capsys.readouterr()
    assert main(['coverage-import','--root',str(root),'--artifact',str(f),'--sha256',sha(f),'--manifest',str(m)])==0;capsys.readouterr()
    call(root,'task_prepare',{'task':TASK,'paths':[next(iter(pins))]},save=True)
    call(root,'change_review',{'task':TASK},save=True)
    result=call(root,'task_complete',{'task':TASK});observed={r['id']:r['status'] for r in result['checks']}
    assert observed=={'case/PASS':'PASS','case/FAIL':'FAIL','case/SKIP':'SKIP'}
    assert not result['ready_for_review'] and not result['accepted'] and not result['business_rule_verified']
