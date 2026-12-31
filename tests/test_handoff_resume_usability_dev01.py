"""Generic predeclared controls; not executed at source freeze."""
import json
import subprocess
from projectmap import handoff_bundle as hb,worklog
from projectmap.freshness import update,sha
from test_scope_workflow_dev03 import call


def repo(tmp_path,monkeypatch):
    root=tmp_path.resolve();monkeypatch.setenv('GIT_CEILING_DIRECTORIES',str(root.parent))
    def git(*args):return subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True).stdout
    git('init','--template=');git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid');git('config','core.autocrlf','false');git('config','commit.gpgsign','false')
    (root/'app.py').write_text('def f():\n    return 1\n',encoding='utf8')
    (root/'intent.md').write_text('Explicit task goal\nOwner decision proposal, not accepted\n',encoding='utf8')
    (root/'.gitignore').write_text('.projectmap/\ndocs/PROJECT-MAP.md\n',encoding='utf8')
    git('add','--','app.py','intent.md','.gitignore');git('commit','-m','initial')
    assert update(root)==0
    return root,git


def test_native_digest_and_empty_review_blockers(tmp_path,monkeypatch):
    root,_=repo(tmp_path,monkeypatch);task='generic-handoff'
    call(root,'task_prepare',{'task':task,'paths':['app.py']},save=True)
    call(root,'change_review',{'task':task},save=True)
    call(root,'agent_handoff',{'task':task,'summary':'Advisory prose must not be a goal','next':'Inspect'},save=True)
    native=worklog.latest(root,task,'handoff');res=call(root,'task_resume',{'task':task});proof=hb.assemble(root,task)
    assert res['handoff']['digest']==worklog.digest(native)==proof['record_ids']['handoff']==proof['authored_reference_record']
    assert set(res['review']['blockers'])<=set(proof['blockers'])
    assert {'no_required_checks_declared','missing_evidence'}<=set(proof['blockers'])
    assert proof['checks']==[] and proof['goals']==[{'status':'UNKNOWN'}] and proof['decisions']==[]
    assert not proof['tests_executed'] and not proof['release_authorized']
    assert 'Advisory prose must not be a goal' not in json.dumps(proof)
    first=hb.publish(root,task);assert hb.status(root,task)['status']=='CURRENT_GENERATION'
    assert hb.publish(root,task)['status']=='UNCHANGED'


def test_explicit_goal_proposal_pin_and_legacy_unknown(tmp_path,monkeypatch):
    root,_=repo(tmp_path,monkeypatch);task='generic-reference';source='intent.md'
    call(root,'task_prepare',{'task':task,'paths':['app.py']},save=True)
    entry=call(root,'record_lesson',{'task':task,'paths':['app.py'],'source':source,'summary':'Claimed decision','reason':'Task rationale'},save=True)
    record=worklog.latest(root,task,'proposal');pin=sha(root/source);assert record['data']['source_sha256']==pin
    # Simulate earlier schema in this disposable fixture only; no source pin existed.
    legacy=dict(record,data={k:v for k,v in record['data'].items() if k!='source_sha256'})
    legacy_path=worklog.folder(root,task)/'00000000_legacy_proposal.json'
    legacy_path.write_text(json.dumps(dict(legacy,checksum=worklog.digest(legacy))),encoding='utf8')
    ref=dict(kind='goal',path=source,line=1,sha256=pin)
    call(root,'agent_handoff',{'task':task,'summary':'Advisory','next':'Inspect','note_refs':[ref]},save=True)
    p=hb.assemble(root,task);assert p['goals'][0]['path']==source and p['goals'][0]['currentness']=='CURRENT_REFERENCE'
    assert p['decisions']==[] and {x['currentness'] for x in p['decision_proposals']}=={'CURRENT_REFERENCE','UNKNOWN'}
    assert all(x['status']=='proposed' and x['approval']=='UNKNOWN' and not x['enforced'] for x in p['decision_proposals'])
    assert 'Claimed decision' not in json.dumps(p)
    (root/source).write_text('Changed goal\n',encoding='utf8');assert update(root)==0
    p=hb.assemble(root,task);assert p['goals'][0]['currentness']=='HISTORIC'
    assert {x['currentness'] for x in p['decision_proposals']}=={'HISTORIC','UNKNOWN'} and not p['decisions']


def test_current_graph_is_not_clean_git_worktree(tmp_path,monkeypatch):
    root,git=repo(tmp_path,monkeypatch);task='generic-worktree'
    call(root,'task_prepare',{'task':task,'paths':['app.py']},save=True)
    (root/'app.py').write_text('def f():\n    return 2\n',encoding='utf8')
    git('add','--','app.py')
    (root/'app.py').write_text('def f():\n    return 3\n',encoding='utf8')
    (root/'extra.py').write_text('def g():\n    return 4\n',encoding='utf8')
    assert update(root)==0
    p=hb.assemble(root,task);b=p['basis'];w=b['worktree_vs_head']
    assert b['map_verified'] and b['dirty_basis']=='indexed_snapshot_delta' and not any(b['dirty'].values())
    assert w['status']=='OBSERVED_VISIBLE' and w['net_changed']==['app.py'] and w['staged_changed']==['app.py'] and w['unstaged_changed']==['app.py'] and 'extra.py' in w['untracked']
    assert w['attribution']==w['approval']==w['whole_worktree_clean']=='UNKNOWN'
    assert not p['tests_executed'] and not p['release_authorized']
    assert hb._worktree_vs_head(root,{'app.py':'x'},{'head':None},False)['status']=='UNKNOWN'
    git('config','filter.disallowed.clean','false')
    assert hb._worktree_vs_head(root,{'app.py':'x'},b['git'],False)['reason']=='git_external_configuration_unverified'


def test_scope_never_reads_unscoped_proposals_or_git_paths(tmp_path,monkeypatch):
    from test_scope_workflow_dev03 import fixture,profiles,manifest,TARGET,SECRET,PRIVATE
    root=fixture(tmp_path);p=profiles(root);manifest(root,'limited',p);assert update(root)==0
    call(root,'task_prepare',{'task':'limited','paths':[TARGET]},save=True)
    original=hb._git
    def no_paths(root,args):
        assert not any(x in args for x in ('diff','ls-files','status'))
        return original(root,args)
    monkeypatch.setattr(hb,'_git',no_paths)
    def no_worktree(*args,**kwargs):raise AssertionError('scoped Git path query')
    monkeypatch.setattr(hb,'_worktree_git',no_worktree)
    def no_proposals(*args,**kwargs):raise AssertionError('unscoped proposal access')
    monkeypatch.setattr(worklog,'proposals',no_proposals)
    result=hb.assemble(root,'limited');wire=json.dumps(result)
    assert result['basis']['worktree_vs_head']['status']=='UNKNOWN' and result['basis']['worktree_vs_head']['reason']=='active_scope'
    assert not result['decision_proposals'] and SECRET not in wire and PRIVATE not in wire
    assert not result['release_authorized'] and not result['tests_executed']
