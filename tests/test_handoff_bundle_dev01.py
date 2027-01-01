"""Predeclared developer controls; no project or test runtime executed at freeze."""
import json
from pathlib import Path
import pytest
from projectmap import handoff_bundle as hb

def payload(root,task,version=1,authority=None):
    from projectmap.transfer import assess
    result=dict(schema=1,task=task,basis=dict(authority=authority,map_verified=True,visible_inputs_sha256=str(version),scope_limited=authority is not None),record_ids={},stage='review',goals=[{'status':'UNKNOWN'}],constraints=[],decisions=[],verified_facts=[],checks=[{'id':'case/open','status':'NOT RUN'}],blockers=['case/open'],hypotheses=[],questions=[],risks=[],last_result=[{'status':'UNKNOWN'}],next_effect_refs=[],next_safe_step={'tool':'change_context','args':{'task':task},'expected_effect':'Inspect'},release_authorized=False,tests_executed=False,business_rule_verified=False)
    result['transfer']=assess(result)
    return result

def fixture(monkeypatch,tmp_path):
    root=tmp_path.resolve();state={'version':1,'scope':None}
    def position(root,task):
        return root/'private'/('unscoped' if state['scope'] is None else state['scope'])/task,None,None
    monkeypatch.setattr(hb,'_position',position)
    monkeypatch.setattr(hb,'assemble',lambda root,task: payload(root,task,state['version'],state['scope']))
    monkeypatch.setattr(hb,'authority',lambda *_:None)
    monkeypatch.setattr(hb,'load_config_public',lambda *_:None)
    return root,state

def test_atomic_crash_before_commit_and_after_commit(monkeypatch,tmp_path):
    root,state=fixture(monkeypatch,tmp_path)
    first=hb.publish(root,'task1'); assert first['status']=='PUBLISHED'
    prior=(root/'private/unscoped/task1/current.json').read_bytes()
    assert hb.publish(root,'task1')['status']=='UNCHANGED'
    assert (root/'private/unscoped/task1/current.json').read_bytes()==prior
    state['version']=2
    for phase in ('before_generation_rename','before_pointer_commit'):
        def fail(point):
            if point==phase:raise RuntimeError('fault')
        with pytest.raises(RuntimeError):hb.publish(root,'task1',fault=fail)
        assert (root/'private/unscoped/task1/current.json').read_bytes()==prior
    assert hb.status(root,'task1')['status']=='HISTORIC_OR_STALE'
    def fail_after(point):
        if point=='after_pointer_commit':raise RuntimeError('fault')
    with pytest.raises(RuntimeError):hb.publish(root,'task1',fault=fail_after)
    assert hb.status(root,'task1')['status']=='CURRENT_GENERATION'
    assert hb.publish(root,'task1')['status']=='UNCHANGED'

def test_source_race_and_independent_edit_never_pointer_commit(monkeypatch,tmp_path):
    root,state=fixture(monkeypatch,tmp_path);hb.publish(root,'task1');p=root/'private/unscoped/task1/current.json';prior=p.read_bytes();state['version']=2
    def concurrent(point):
        if point=='before_pointer_commit':state['version']=3
    with pytest.raises(ValueError):hb.publish(root,'task1',fault=concurrent)
    assert p.read_bytes()==prior

def test_tampered_generation_and_exact_pointer_recovery(monkeypatch,tmp_path):
    root,state=fixture(monkeypatch,tmp_path);r=hb.publish(root,'task1');home=root/'private/unscoped/task1';p=home/'current.json';original=p.read_bytes();p.write_bytes(b'bad')
    assert hb.status(root,'task1')['status']=='UNAVAILABLE_OR_STALE'
    assert hb.recover(root,'task1')['status']=='RECOVERED_CURRENT' and p.read_bytes()==original
    (root/r['artifacts']['handoff.md']).write_bytes(b'tampered')
    assert hb.status(root,'task1')['status']=='UNAVAILABLE_OR_STALE'
    with pytest.raises(ValueError):hb.recover(root,'task1')

def test_render_deterministic_exact_projection_and_escaping(tmp_path):
    p=payload(tmp_path,'task1');p['goals']=[{'text':'<script>alert(1)</script> ```','status':'UNKNOWN'}]
    generation,files=hb.render(p);assert hb.render(p)==(generation,files)
    assert json.loads(files['handoff.json'])==dict(generation=generation,**p)
    assert b'<script>' not in files['handoff.html'] and b'&lt;script&gt;' in files['handoff.html']
    assert b'````json' in files['handoff.md']

def test_notes_identity_and_secret_rejection_unscoped(tmp_path):
    root=tmp_path.resolve();p=root/'note.md';p.write_text('Task goal\npassword=do_not_persist\n',encoding='utf8')
    h=hb.bytehash(p.read_bytes());ref=dict(kind='goal',path='note.md',line=1,sha256=h)
    assert hb.note_refs(root,[ref])==[ref]
    with pytest.raises(ValueError):hb.note_refs(root,[dict(ref,line=2)])
    with pytest.raises(ValueError):hb.note_refs(root,[dict(ref,path='../outside.md')])
    p.write_text('Different\n',encoding='utf8')
    with pytest.raises(ValueError):hb.note_refs(root,[ref])


def test_actual_scope_projection_handoff_narrow_restore(tmp_path,monkeypatch):
    from test_scope_workflow_dev03 import fixture as scope_fixture,profiles,manifest,call,TARGET,SECRET,PRIVATE,DRAFT,GOAL
    from projectmap.freshness import update
    root=scope_fixture(tmp_path);p=profiles(root);manifest(root,'wide',p);assert update(root)==0
    call(root,'task_prepare',{'task':'wide-task','paths':[SECRET]},save=True)
    call(root,'agent_handoff',{'task':'wide-task','summary':DRAFT,'next':DRAFT},save=True)
    first=hb.publish(root,'wide-task');assert first['status']=='PUBLISHED'
    wide_home=(root/first['artifacts']['handoff.json']).parent.parent
    assert DRAFT not in (root/first['artifacts']['handoff.json']).read_text('utf8')
    manifest(root,'limited',p);assert update(root)==0
    base=Path.open;opened=[]
    def monitor(self,*a,**kw):
        if self.is_relative_to(wide_home):opened.append(str(self));raise AssertionError('Prior scope bundle read')
        return base(self,*a,**kw)
    monkeypatch.setattr(Path,'open',monitor)
    assert hb.status(root,'wide-task')['status']=='NO_CURRENT_SCOPE_BUNDLE'
    call(root,'task_prepare',{'task':'limited-task','paths':[TARGET]},save=True)
    limited=hb.publish(root,'limited-task');wire=(root/limited['artifacts']['handoff.json']).read_text('utf8')
    assert GOAL in wire and all(x not in wire for x in (DRAFT,PRIVATE,SECRET)) and not opened
    assert hb.status(root,'limited-task')['status']=='CURRENT_GENERATION'
    monkeypatch.setattr(Path,'open',base);manifest(root,'wide',p);assert update(root)==0
    # Exact authority restoration may return historic if the sealed graph
    # generation was rebuilt; never present a wrong-scope bundle as current.
    assert hb.status(root,'wide-task')['status'] in ('HISTORIC_OR_STALE','CURRENT_GENERATION')
    assert hb.status(root,'limited-task')['status']=='NO_CURRENT_SCOPE_BUNDLE'

def test_actual_unscoped_git_edit_rename_delete_and_distinct_head(tmp_path,monkeypatch):
    from projectmap.freshness import update
    from test_scope_workflow_dev03 import call
    import subprocess
    root=tmp_path.resolve();monkeypatch.setenv('GIT_CEILING_DIRECTORIES',str(root.parent))
    def git(*args):return subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True).stdout
    git('init','--template=');git('config','user.name','Fixture');git('config','user.email','fixture@example.invalid');git('config','core.autocrlf','false');git('config','commit.gpgsign','false')
    (root/'app.py').write_text('def f():\n    return 1\n',encoding='utf8');(root/'notes.md').write_text('Goal written by fixture\nOpen question\nRejected hypothesis\n',encoding='utf8')
    (root/'.gitignore').write_text('.projectmap/\ndocs/PROJECT-MAP.md\n',encoding='utf8');git('add','--','app.py','notes.md','.gitignore');git('commit','-m','initial')
    assert update(root)==0
    call(root,'task_prepare',{'task':'a','paths':['app.py']},save=True)
    ref=dict(kind='goal',path='notes.md',line=1,sha256=hb.bytehash((root/'notes.md').read_bytes()))
    call(root,'agent_handoff',{'task':'a','summary':'advisory only','next':'inspect','note_refs':[ref]},save=True)
    first=hb.publish(root,'a');assert hb.status(root,'a')['status']=='CURRENT_GENERATION';assert hb.publish(root,'a')['status']=='UNCHANGED'
    assert hb.status(root,'b')['status']=='NO_CURRENT_SCOPE_BUNDLE'
    (root/'app.py').write_text('def f():\n    return 2\n',encoding='utf8');assert hb.status(root,'a')['status']=='HISTORIC_OR_STALE'
    (root/'app.py').write_text('def f():\n    return 1\n',encoding='utf8');git('commit','--allow-empty','-m','same tree different head')
    assert hb.status(root,'a')['status']=='HISTORIC_OR_STALE'
    (root/'notes.md').rename(root/'renamed.md');assert hb.status(root,'a')['status']=='HISTORIC_OR_STALE'
    (root/'renamed.md').unlink();assert hb.status(root,'a')['status']=='HISTORIC_OR_STALE'
    # The source record remains immutable and is never silently rebound.
    assert (root/first['artifacts']['handoff.json']).is_file()
