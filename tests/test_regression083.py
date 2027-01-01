"""Regression planning works before update and never overrides a release check."""
from copy import deepcopy
import os
import json
from pathlib import Path
import subprocess
import sys

import pytest

from projectmap import mcp_server, regression
from projectmap.freshness import MODEL, RECEIPT, sha, update, verify
from projectmap.portable import configure
from projectmap.release import read_model, release_impact


def put(root, name, data):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf8')
    return path


def project(root, profile=True):
    put(root, '.projectmap/config.yaml', 'title: Sample\nignore: ["docs/**", ".projectmap/**", "ignore/**"]\n')
    files = {'engine.py': 'def parse(x):\n return x+1\ndef close(): return 42\n',
             'api.py': 'from engine import parse\ndef get(): return parse(1)\n',
             'queue.py': 'def submit(): return 1\n', 'screen.py': 'def start(): return 1\n',
             'other.py': 'def check(): return True\n',
             'tests/test_api.py': 'from api import get\ndef test_get(): assert get()==2\n',
             'tests/test_shared.py': 'def test_job(): pass\n',
             'tests/test_other.py': 'def test_independent(): pass\n'}
    pins = {k: sha(put(root, k, v)) for k, v in files.items()}
    old = sha(put(root, 'archive/engine.py', 'def parse(x): return x\n'))
    if profile:
        def route(step, test, *resources):
            return dict(title=step, steps=[step], tests=['tests/test_'+test+'.py'], states=['initial'],
                        invariants=['once'], negative=['retry'], resources=list(resources),
                        contract=dict(input='start', output='done', error='stop'))
        routes = {'A':route('engine.py::parse', 'api', 'pipe'),
                  'B':route('queue.py::submit', 'shared', 'pipe','link'),
                  'C':route('screen.py::start', 'shared', 'link'),
                  'D':route('other.py::check', 'other','device'),
                  'E':route('api.py::get', 'api','client')}
        checks = {'api':dict(journeys=['A','E'], entrypoint='http', test='tests/test_api.py'),
                  'manual':dict(journeys=['C'], entrypoint='manual'),
                  'always':dict(journeys=[], required=True, entrypoint='manual')}
        put(root, MODEL, dict(schema=1, active='active', profiles={
            'active':dict(version='2', pins=pins, journeys=routes, mandatory_journeys=['D'], checks=checks),
            'old':dict(version='1', pins={'archive/engine.py':old})}))
    assert update(root) == 0
    return mcp_server.Graph(root, root/'.projectmap/out/graph.json')


def plan(graph, **args):
    return json.loads(regression.regression_plan(graph, args))


def test_two_snapshots_and_strict_release(tmp_path):
    g = project(tmp_path)
    put(tmp_path, 'engine.py', 'def parse(x):\n return x+2\ndef close(): return 42\n')
    before = {p:sha(p) for p in tmp_path.rglob('*') if p.is_file()}
    r = plan(g)
    assert r['symbols']['modified'] == ['engine.py::parse']
    assert r['journey_order'][0] == 'A' and r['journeys']['A']['reason'] == 'symbol'
    assert r['journeys']['B']['resource'] == 'pipe' and r['journeys']['C']['via'] == 'B'
    assert r['journeys']['C']['negative'] == ['retry']
    assert r['journeys']['D']['reason'] == 'mandatory' and r['tests']['tests/test_other.py']['required']
    assert r['check_order'] == ['api','manual','always'] and r['checks']['manual']['test'] is None
    assert r['sealed_baseline'] and not r['tests_executed'] and not r['can_skip_tests']
    assert r['impact']['baseline']['tests/test_api.py']['via'] == 'api.py'
    assert r['impact']['working']['api.py']['via'] == 'engine.py'
    assert not r['without_test_witness'] and not verify(tmp_path)['ok']
    with pytest.raises(ValueError):
        release_impact(g, {'query':'parse'})
    assert before == {p:sha(p) for p in tmp_path.rglob('*') if p.is_file()}


def test_planning_and_actual_changes_are_additive(tmp_path):
    g = project(tmp_path)
    assert plan(g)['seeds']==[]
    put(tmp_path, 'other.py','def check(): return False\n')
    put(tmp_path, 'archive/engine.py','def parse(x): return 3\n')
    put(tmp_path, 'ignore/x.py','')
    put(tmp_path, '.env','ignored')
    r = plan(g, queries=['parse'])
    assert r['seeds']==['engine.py','other.py'] and r['outside_profile']==[]
    assert 'archive/engine.py' not in json.dumps(r)
    assert r['journeys']['D']['required'] and r['journeys']['D']['reason']=='symbol'
    assert 'archive/engine.py' not in r['impact']['baseline']
    with pytest.raises(ValueError):
        plan(g,profile='old')
    with pytest.raises(ValueError):
        plan(g, profile='missing')
    with pytest.raises(ValueError):
        plan(g, queries=['archive/engine.py::parse'])


def test_no_profile_detect_add_remove_and_old_calls(tmp_path):
    g = project(tmp_path, False)
    with pytest.raises(ValueError):
        plan(g, queries=['parse'])
    with pytest.raises(ValueError):
        plan(g, profile='none')
    (tmp_path/'engine.py').unlink()
    put(tmp_path, 'tests/test_new.py','from api import get\ndef test_created(): get()\n')
    r = plan(g)
    assert r['changes']['removed']==['engine.py'] and 'engine.py::parse' in r['symbols']['removed']
    assert 'tests/test_api.py' in r['tests'] and 'tests/test_new.py' in r['tests']
    assert r['impact']['baseline']['api.py']['via']=='engine.py'
    assert 'engine.py' not in r['impact']['working']
    assert 'no_declared_journeys' in r['warnings'] and r['journeys']=={}


def test_new_dependency_is_found_only_in_working_copy(tmp_path):
    g = project(tmp_path, False)
    put(tmp_path,'extra.py','def new_feature():return 4\n')
    put(tmp_path,'tests/test_consumer.py','from extra import new_feature\n')
    # The test already exists in the index but its import was initially unresolved.
    (tmp_path/'extra.py').unlink()
    assert update(tmp_path)==0
    g.reload()
    put(tmp_path,'extra.py','def new_feature():return 4\n')
    r = plan(g)
    assert r['changes']['added']==['extra.py']
    assert r['impact']['working']['tests/test_consumer.py']['via']=='extra.py'
    assert not r['impact']['baseline'] and r['tests']['tests/test_consumer.py']['graph_match']


def test_depth_and_missing_test(tmp_path):
    g = project(tmp_path)
    r = plan(g, queries=['engine.py'],depth=0)
    assert 'api.py' in r['truncated_at']['baseline'] and 'depth_limit' in r['warnings']
    assert 'E' not in r['journeys']  # same test script does not connect two journeys
    (tmp_path/'tests/test_api.py').unlink()
    r = plan(g,queries=['engine.py::parse'])
    assert r['missing_tests']==['tests/test_api.py'] and not r['checks']['api']['available']
    assert 'engine.py' in r['without_test_witness'] and r['review_required']


def test_stale_config_and_graph(tmp_path):
    g = project(tmp_path)
    path = tmp_path/MODEL
    original = path.read_bytes()
    path.write_bytes(original+b' ')
    with pytest.raises(ValueError):
        plan(g)
    path.write_bytes(original)
    g.path.write_bytes(g.path.read_bytes()+b' ')
    with pytest.raises(ValueError):
        plan(g)


def test_unsealed_and_uncovered(tmp_path):
    g = project(tmp_path, False)
    (tmp_path/RECEIPT).unlink()
    r = plan(g,queries=['screen.py'])
    assert 'unsealed_baseline' in r['warnings'] and r['without_test_witness']==['screen.py']
    assert not r['tests'] and not r['can_skip_tests']


def test_invalid_declarations(tmp_path):
    g = project(tmp_path)
    origin = json.loads((tmp_path/MODEL).read_text('utf8'))
    for edit in (lambda p:p.update(mandatory_journeys=['X']),
                 lambda p:p['journeys']['A'].update(negative=[]),
                 lambda p:p['journeys']['A'].update(files=['archive/engine.py']),
                 lambda p:p['journeys']['A'].update(resources=['']),
                 lambda p:p['checks']['manual'].update(test='tests/test_api.py'),
                 lambda p:p['checks']['api'].update(test='tests/test_other.py'),
                 lambda p:p['checks']['api'].update(journeys=['X'])):
        model = deepcopy(origin)
        edit(model['profiles']['active'])
        put(tmp_path,MODEL,model)
        g.data['source']['metadata'][MODEL]=sha(tmp_path/MODEL)
        with pytest.raises(ValueError):
            read_model(tmp_path,g.data)


def test_racing_edit_fails_closed(tmp_path,monkeypatch):
    g = project(tmp_path,False)
    put(tmp_path,'other.py','x=1')
    original = regression.build_graph
    def race(*a,**kw):
        data = original(*a,**kw)
        put(tmp_path,'other.py','x=2')
        return data
    monkeypatch.setattr(regression,'build_graph',race)
    with pytest.raises(ValueError):
        plan(g)


def test_declared_asset_and_compact_report(tmp_path):
    g=project(tmp_path)
    model=json.loads((tmp_path/MODEL).read_text('utf8'))
    profile=model['profiles']['active']
    profile['pins']['panel.css']=sha(put(tmp_path,'panel.css','.title { color: red }'))
    profile['journeys']['A']['files']=['panel.css']
    put(tmp_path,MODEL,model)
    assert update(tmp_path)==0
    g.reload()
    put(tmp_path,'panel.css','.title { color: blue }')
    full=plan(g)
    compact=plan(g,compact=True)
    assert full['journeys']['A']['matched']==['panel.css'] and not full['without_test_witness']
    assert compact['check_order']==full['check_order'] and compact['journey_order']==full['journey_order']
    assert compact['required_checks']==['always'] and compact['required_journeys']==['D']
    assert compact['manual_checks']==['always','manual'] and 'impact' not in compact
    assert compact['tests']==sorted(full['tests']) and not compact['can_skip_tests']


def test_shared_test_covers_both_changed_inputs(tmp_path):
    g=project(tmp_path,False)
    put(tmp_path,'tests/test_both.py','import screen\nimport other\n')
    assert update(tmp_path)==0
    g.reload()
    r=plan(g,queries=['screen.py','other.py','queue.py'])
    assert r['without_test_witness']==['queue.py']
    assert r['impact']['baseline']['tests/test_both.py']['inferred']


def test_strong_and_inferred_file_witnesses_are_separate(tmp_path):
    g=project(tmp_path)
    put(tmp_path,'engine.py','def parse(x):return x+2\ndef close(): return 42\n')
    put(tmp_path,'untracked.rs','pub fn entry() -> u8 { 2 }\n')
    r=plan(g)
    assert r['outside_profile']==[] and r['seeds']==['engine.py']
    assert 'outside_profile' not in r['warnings'] and 'untracked.rs' not in json.dumps(r)
    assert 'engine.py::parse' in r['journeys']['A']['symbols']


def test_cargo_integration_tests_use_their_own_library(tmp_path, monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(Path(__file__).resolve().parents[1]/'assets/grammars'))
    put(tmp_path,'.projectmap/config.yaml','title: Rust\nignore: ["docs/**", ".projectmap/**"]\n')
    for base in ['a','b','broken','off']:
        manifest='[package]\nname="sample-lib"\n'
        if base=='broken':
            manifest = '[broken'
        if base=='off':
            manifest += 'autotests=false\n'
        put(tmp_path,base+'/Cargo.toml',manifest)
        put(tmp_path,base+'/src/lib.rs','pub fn count(x: u32) -> u32 { x + 1 }\n')
        put(tmp_path,base+'/tests/client.rs','use sample_lib::count;\n#[test]\nfn ok(){assert_eq!(count(1),2);}\n')
        put(tmp_path,base+'/tests/foreign.rs','// use sample_lib::count;\nuse foreign::count;\n')
    put(tmp_path,'custom/Cargo.toml','[package]\nname="wrapper"\n[lib]\nname="inner"\npath="code/root.rs"\n')
    put(tmp_path,'custom/code/root.rs','pub fn hello() {}\n')
    put(tmp_path,'custom/tests/check.rs','use inner::{hello};\n')
    assert update(tmp_path)==0
    g=mcp_server.Graph(tmp_path,tmp_path/'.projectmap/out/graph.json')
    assert set(plan(g,queries=['custom/code/root.rs'])['tests'])=={'custom/tests/check.rs'}
    assert not plan(g,queries=['broken/src/lib.rs','off/src/lib.rs'])['tests']
    put(tmp_path,'a/src/lib.rs','pub fn count(x: u32) -> u32 { x + 2 }\n')
    r=plan(g)
    assert r['symbols']['modified']==['a/src/lib.rs::count']
    assert set(r['tests'])=={'a/tests/client.rs'}
    link=r['impact']['working']['a/tests/client.rs']
    assert link['how']=='cargo_use' and link['inferred']


def test_cli_and_mcp(tmp_path,monkeypatch):
    for attr in ('SERVER_NAME','TOOLS','HANDLERS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    tool = Path(__file__).resolve().parents[1]/'map.py'
    def cli(*args):
        return subprocess.run([sys.executable,'-B','-X','utf8',str(tool),'call','--root',str(tmp_path),
                               'regression_plan',*args],capture_output=True,encoding='utf8',timeout=50)
    assert cli().returncode and not (tmp_path/'.projectmap/out/graph.json').exists()
    g = project(tmp_path)
    configure(tmp_path,None)
    server=configure(tmp_path,None)
    schemas=[s for s in server.tool_schemas() if s['name']=='regression_plan']
    assert len(schemas)==1 and not schemas[0]['inputSchema']['required']
    assert json.loads(cli('--queries','parse','--depth','2').stdout)==plan(g,queries=['parse'],depth=2)
    assert json.loads(cli('--compact').stdout)==plan(g,compact=True)
    assert cli('--depth','21').returncode and cli('--query','parse').returncode
    msg=dict(jsonrpc='2.0',id=1,method='tools/call',params=dict(name='regression_plan',arguments={}))
    assert json.loads(server.handle(msg,g)['result']['content'][0]['text'])==plan(g)
    for args in [dict(depth=True),dict(queries=[]),dict(depth=21)]:
        msg['params']['arguments']=args
        assert server.handle(msg,g)['error']['code']==-32602


def test_rc7_verified_baseline_remains_advisory_after_upgrade(tmp_path):
    g=project(tmp_path,False)
    graph=json.loads(g.path.read_text('utf8'))
    graph['source']['version']='1.0.0rc7'
    g.path.write_text(json.dumps(graph,ensure_ascii=False),'utf8')
    path=tmp_path/RECEIPT
    saved=json.loads(path.read_text('utf8'));saved['version']='1.0.0rc7'
    saved['artifacts']['.projectmap/out/graph.json']=sha(g.path)
    path.write_text(json.dumps(saved),'utf8');g.reload()
    result=plan(g,queries=['engine.py::parse'])
    assert result['sealed_baseline'] and 'api.py' in result['impact']['baseline']
    assert not result['can_skip_tests'] and not result['tests_executed']
    saved['artifacts']['.projectmap/out/graph.json']='0'*64
    path.write_text(json.dumps(saved),'utf8')
    with pytest.raises(ValueError):plan(g,queries=['engine.py::parse'])
