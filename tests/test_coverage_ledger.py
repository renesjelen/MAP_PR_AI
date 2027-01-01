import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from projectmap import coverage_ledger as ledger
from projectmap.cli import main
from projectmap.mcp_server import Graph, handle, tool_impact


def git(root,*args):
    return subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)


def write(root,name,content):
    p=root/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(content); return p


def make_graph(root):
    assert main(['index','--root',str(root),'--no-metrics','--history-limit','0']) == 0
    return Graph(root,root/'.projectmap/out/graph.json')


def initialize(root):
    root.mkdir(); git(root,'init','--template='); git(root,'config','user.name','Local audit'); git(root,'config','user.email','audit@example.invalid'); git(root,'config','commit.gpgsign','false'); git(root,'config','core.hooksPath',str(root/'.git/no-hooks'))
    write(root,'.gitignore',b'.projectmap/\n')


def artifact(root, external, *, run='r1', partial=False):
    paths=['mod.py','tests/test_mod.py','other.py']
    pins={p:ledger.sha((root/p).read_bytes()) for p in paths}
    capture='a'*64; coverage='b'*64; date='2026-01-01T10:00:00+00:00'
    manifest={'schema':1,'run_id':run,'captured_at':date,'capture_manifest_sha256':capture,'source_files':pins,'artifacts':{'coverage':{'sha256':coverage}}}
    man=write(external,'manifest.json',ledger.packed(manifest)); md=ledger.sha(man.read_bytes())
    reports={f'tests/test_mod.py::{n}':{'outcome':out,'phase_outcomes':ph} for n,out,ph in [('test_a','PASS',{'setup':'PASS','call':'PASS','teardown':'PASS'}),('test_b','FAIL',{'setup':'PASS','call':'FAIL','teardown':'PASS'}),('test_c','SKIP',{'setup':'SKIP','teardown':'PASS'}),('test_d','PASS',{'call':'PASS'})]}
    rows=[]
    for i,(node,report) in enumerate(reports.items()):
        if 'call' not in report['phase_outcomes']: continue
        rows.append({'kind':'line_executed','source_path':'mod.py','source_sha256':pins['mod.py'],'line':2,'nodeid':node,'phase':'call','phase_outcome':report['phase_outcomes']['call'],'test_outcome':report['outcome'],'run_id':run,'captured_at':date,'manifest_sha256':md,'capture_manifest_sha256':capture,'coverage_sha256':coverage,'source_status':'VERIFIED','attribution':'EXACT','assertion_or_business_rule_verified':False,'raw_context':node+'|run'})
    data={'schema':1,'run_id':run,'captured_at':date,'capture_manifest_sha256':capture,'manifest_sha256':md,'source_digest':ledger.sha(ledger.packed(pins)),'source_files':{p:{'status':'VERIFIED','line_count':len((root/p).read_bytes().splitlines())} for p in paths},'test_reports':reports,'observations':rows,'suggested_static_tests':[],'business_rule_verified':False}
    if partial: data['source_files']['other.py']={'status':'UNKNOWN'}
    f=write(external,'imported.json',ledger.packed(data)); return f,ledger.sha(f.read_bytes()),man


@pytest.fixture
def project(tmp_path):
    root=tmp_path/'work'; initialize(root)
    write(root,'mod.py',b'def action():\n    return 3\n')
    write(root,'tests/test_mod.py',b'from mod import action\ndef test_a():\n    assert action() == 3\n')
    write(root,'other.py',b'VALUE = 1\n'); git(root,'add','.'); git(root,'commit','-m','initial')
    g=make_graph(root); inputs=tmp_path/'external'; inputs.mkdir()
    return root,g,inputs


def import_one(project):
    root,g,inputs=project; f,h,m=artifact(root,inputs)
    assert ledger.import_run(g,f,h,m)=={'status':'IMPORTED'}
    return root,g,inputs,f,h,m


def test_unknown_no_ledger(project):
    root,g,_=project
    assert ledger.project(g)['status']=='UNKNOWN'
    assert not (root/ledger.LEDGER).exists()
    assert 'Runtime evidence' not in tool_impact(g,{'query':'mod.py'})
    assert 'UNKNOWN' in tool_impact(g,{'query':'mod.py','runtime_evidence':True})


def test_idempotence_and_conflict(project):
    root,g,inputs,f,h,m=import_one(project)
    path=next((root/ledger.LEDGER).glob('*.json')); before=path.read_bytes()
    assert ledger.import_run(g,f,h,m)=={'status':'ALREADY_IMPORTED'}
    data=json.loads(f.read_bytes()); data['test_reports']['tests/test_mod.py::test_a']['outcome']='UNKNOWN'
    f.write_bytes(ledger.packed(data))
    with pytest.raises(ValueError,match='conflicting'): ledger.import_run(g,f,ledger.sha(f.read_bytes()),m)
    assert path.read_bytes()==before


def test_outcomes_and_mcp_and_map(project,capsys):
    root,g,inputs,f,h,m=import_one(project); result=ledger.project(g)
    by={r['nodeid'].rsplit('::',1)[1]:r['current_outcome'] for r in result['test_results']}
    assert by=={'test_a':'PASS','test_b':'FAIL','test_c':'SKIP','test_d':'UNKNOWN'}
    assert all(r['source_relation']=='CURRENT' for r in result['runtime_observations'])
    assert not result['business_rule_verified']
    msg={'jsonrpc':'2.0','id':8,'method':'tools/call','params':{'name':'impact','arguments':{'query':'mod.py','runtime_evidence':True}}}
    response=handle(msg,g); assert not response['result']['isError']
    p=json.loads(response['result']['content'][0]['text'].split('Runtime evidence (static suggestions above are inferred): ')[1]); assert {r['current_test_outcome'] for r in p['runtime_observations']}=={'PASS','FAIL','UNKNOWN'}
    assert 'test_c' not in json.dumps(p) # no line attribution to skipped test
    capsys.readouterr(); assert main(['map','--root',str(root),'--runtime-evidence'])==0
    assert json.loads(capsys.readouterr().out)['test_results']==result['test_results']


@pytest.mark.parametrize('change',['empty_commit','edit','unrelated','delete','new'])
def test_history_after_change(project,change):
    root,g,*_=import_one(project)
    if change=='empty_commit': git(root,'commit','--allow-empty','-m','next')
    elif change=='edit': write(root,'mod.py',b'def action():\n    return 4\n')
    elif change=='unrelated': write(root,'other.py',b'VALUE=2\n')
    elif change=='delete': (root/'other.py').unlink()
    else: write(root,'new.py',b'NEW=1\n')
    result=ledger.project(g)
    assert result['runtime_observations']
    assert {x['source_relation'] for x in result['runtime_observations']}=={'HISTORIC'}
    assert {x['current_outcome'] for x in result['test_results']}=={'UNKNOWN'}


def test_denied_nodeid_no_disclosure(project):
    root,g,*_=import_one(project)
    write(root,'.projectmap/config.yaml',b'ignore: ["tests/**"]\n')
    result=ledger.project(g)
    assert 'tests/test_mod.py' not in json.dumps(result)
    assert not result['test_results'] and not result['runtime_observations']


def test_denied_source_no_disclosure(project):
    root,g,*_=import_one(project)
    write(root,'.projectmap/config.yaml',b'ignore: [mod.py]\n')
    result=ledger.project(g)
    assert '"source_path": "mod.py"' not in json.dumps(result)
    assert not result['runtime_observations']


def test_wrong_pin_partial_and_manifest_tamper(project):
    root,g,inputs=project; f,h,m=artifact(root,inputs,partial=True)
    with pytest.raises(ValueError): ledger.import_run(g,f,'0'*64,m)
    with pytest.raises(ValueError): ledger.import_run(g,f,h,m)
    f,h,m=artifact(root,inputs); m.write_bytes(m.read_bytes()+b' ')
    with pytest.raises(ValueError): ledger.import_run(g,f,h,m)
    assert not (root/ledger.LEDGER).exists()


def test_traversal_and_deleted_source(project):
    root,g,inputs=project; f,h,m=artifact(root,inputs); data=json.loads(f.read_bytes()); data['observations'][0]['source_path']='../mod.py'; f.write_bytes(ledger.packed(data))
    with pytest.raises(ValueError): ledger.import_run(g,f,ledger.sha(f.read_bytes()),m)
    f,h,m=artifact(root,inputs); (root/'other.py').unlink()
    with pytest.raises(ValueError): ledger.import_run(g,f,h,m)


def test_symlink_or_reparse_refusal(project):
    root,g,inputs=project; f,h,m=artifact(root,inputs); link=inputs/'link.json'
    try: link.symlink_to(f)
    except OSError: pytest.skip('platform denies symbolic-link creation')
    with pytest.raises(ValueError): ledger.import_run(g,link,h,m)
    outside=inputs/'out'; outside.mkdir(); parent=root/'.projectmap/observations'; parent.mkdir(exist_ok=True)
    (root/ledger.LEDGER).symlink_to(outside,target_is_directory=True)
    with pytest.raises(ValueError): ledger.import_run(g,f,h,m)
    assert not list(outside.iterdir())


def test_optional_dependency_not_required(project,monkeypatch):
    import builtins
    real=builtins.__import__
    def deny(name,*args,**kwargs):
        if name=='coverage' or name.startswith('coverage.'): raise ImportError('optional dependency unavailable')
        return real(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',deny)
    root,g,*_=import_one(project)
    assert ledger.project(g)['status']=='OBSERVED'


def test_pinned_actual_normalized_artifact(tmp_path, capsys):
    env=os.getenv('PROJECTMAP_ACTUAL_COVERAGE_DIRECTORY')
    if not env: pytest.skip('explicit actual artifact directory not provided')
    external=Path(env); root=tmp_path/'actual-reproduction'; initialize(root)
    f=external/'normalized-actual/imported.json'; m=external/'normalized-actual/normalized-manifest.json'
    h='439e9cdf7b96cabb71a6c869cb52832a47a05c29bd327544f6f591a761375f85'
    assert ledger.sha(f.read_bytes())==h
    manifest=json.loads(m.read_bytes())
    for p,d in manifest['source_files'].items():
        raw=(external/'source-copy'/p).read_bytes(); assert ledger.sha(raw)==d; write(root,p,raw)
    git(root,'add','-f','--',*manifest['source_files'],'.gitignore'); git(root,'commit','-m','captured source copy')
    g=make_graph(root); capsys.readouterr()
    assert main(['coverage-import','--root',str(root),'--artifact',str(f),'--sha256',h,'--manifest',str(m)])==0
    assert json.loads(capsys.readouterr().out)['status']=='IMPORTED'
    observed=ledger.project(g); assert len(observed['runtime_observations'])==len(json.loads(f.read_bytes())['observations'])
    assert {r['current_outcome'] for r in observed['test_results']}=={'PASS','FAIL','SKIP'}
    assert all(r['current_test_outcome']!='PASS' for r in observed['runtime_observations'] if r['recorded_test_outcome']!='PASS')
    assert main(['map','--root',str(root),'--runtime-evidence'])==0
    assert json.loads(capsys.readouterr().out)==observed


def test_active_profile_revokes_static_and_runtime_impact(project):
    root,g,inputs=project
    write(root,'tests/test_visible.py',b'from mod import action\ndef test_visible():\n    assert action()==3\n')
    git(root,'add','.'); git(root,'commit','-m','visible control')
    pins={p:ledger.sha((root/p).read_bytes()) for p in ['mod.py','tests/test_mod.py','tests/test_visible.py','other.py']}
    model={'schema':1,'active':'full','profiles':{'full':{'version':'one','pins':pins},'narrow':{'version':'two','pins':{p:v for p,v in pins.items() if p!='tests/test_mod.py'}}}}
    write(root,'.projectmap/release.json',ledger.packed(model)); g=make_graph(root)
    f,h,m=artifact(root,inputs); assert ledger.import_run(g,f,h,m)=={'status':'IMPORTED'}
    def message(projection): return {'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'impact','arguments':{'query':'mod.py','runtime_evidence':projection}}}
    for enabled in (False,True):
        reply=handle(message(enabled),g); assert not reply['result']['isError']; assert 'tests/test_mod.py' in json.dumps(reply) and 'tests/test_visible.py' in json.dumps(reply)
    model['active']='narrow'; write(root,'.projectmap/release.json',ledger.packed(model))
    for enabled in (False,True):
        reply=handle(message(enabled),g); assert reply['result']['isError']; assert 'tests/test_mod.py' not in json.dumps(reply)
    reindexed=make_graph(root)
    for same_or_new in (g,reindexed):
        for enabled in (False,True):
            reply=handle(message(enabled),same_or_new); assert not reply['result']['isError']; text=json.dumps(reply)
            assert 'tests/test_mod.py' not in text and 'tests/test_visible.py' in text
            assert 'tests/test_mod.py' not in tool_impact(same_or_new,{'query':'mod.py','runtime_evidence':enabled})
    assert 'tests/test_mod.py' not in tool_impact(reindexed,{'query':'tests/test_mod.py','runtime_evidence':True})


def test_regression_rerun_history_prioritizes_attributed_failure(project):
    from projectmap.regression import regression_plan
    root,g,*_=import_one(project)
    write(root,'mod.py',b'def action():\n    return 4\n')
    plan=json.loads(regression_plan(g,{'runtime_evidence':True}))
    history=plan['observed_reruns']
    assert history['status']=='SUGGESTED'
    assert history['items'][0]['nodeid']=='tests/test_mod.py::test_b'
    assert {row['nodeid'].rsplit('::',1)[1] for row in history['items']}=={'test_a','test_b','test_d'}
    assert all(row['run_again'] and row['current_outcome']=='UNKNOWN' and row['source_relation']=='HISTORIC' for row in history['items'])
    assert all(row['evidence'][0]['path']=='mod.py' and row['evidence'][0]['historical_lines']==[2] for row in history['items'])
    assert not plan['can_skip_tests'] and not plan['tests_executed']
    assert not history['can_skip_tests'] and not history['tests_executed']
    assert not ledger.rerun_suggestions(g,{'other.py'})['items']


def test_rerun_projection_filters_denied_tests(project):
    root,g,*_=import_one(project)
    write(root,'.projectmap/config.yaml',b'ignore: ["tests/**"]\n')
    history=ledger.rerun_suggestions(g,{'mod.py'})
    assert not history['items'] and 'tests/test_mod.py' not in json.dumps(history)
