"""Regression tests for the portable CLI and the server, no user project required."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from projectmap import hooks
from projectmap.cli import main
from projectmap.comparison import compare
from projectmap.freshness import sha, update, verify
from projectmap.mcp_server import Graph
from projectmap.release import read_model, release_context, release_impact, scoped_graph
from projectmap.task_tools import detect_changes, get_symbol_source, trace_flow

TOOL = Path(__file__).resolve().parents[1] / 'map.py'


def write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    path.write_text(text, encoding='utf8')
    return path


def call(root, *args, data='', rc=0):
    proc = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(TOOL), *args, '--root', str(root)],
                          cwd=root, input=data, text=True, capture_output=True, timeout=60, encoding='utf8')
    assert proc.returncode == rc, (proc.stdout, proc.stderr)
    return proc.stdout


def graph(root):
    return Graph(root, root / '.projectmap/out/graph.json')


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL.parent/'assets/grammars'))
    root = tmp_path / 'Проект'
    root.mkdir()
    write(root, '.projectmap/config.yaml', "title: Draft\nignore: ['cache/**']\ntargets: {files: 0.9}\n")
    files = {
        'new/view.js': "function runNow(){return fetch('/notes',{method:'POST'})}\n",
        'new/panel.py': "from aiohttp import web as w\nclass Panel:\n def routes(self):\n  return [w.post('/notes',self.write)]\n async def write(self,request): return 12\n",
        'new/test_panel.py': 'def test_note(): assert True\n',
        'old/view.js': "function runNow(){return 11}\nfunction oldOnly(){return 11}\n",
        'new/Client.cs': 'class Client { public int Read(){ return 12; } }\n',
        'new/engine.rs': 'pub fn measure() -> i32 { 12 }\n',
        'new/codec.cpp': 'int read_video(){ return 1; }\n',
    }
    pins = {k: sha(write(root, k, v)) for k, v in files.items()}
    for n in range(10):
        write(root, f'assets/{n}.txt', 'abc')
    route = dict(title='Создание записи', terms=['созда запис'],
                 steps=['new/view.js::runNow','new/panel.py::Panel.write'],
                 contract=dict(input='text',output='id',error='400'), invariants=['only once'],
                 states=['pending','created'], tests=['new/test_panel.py'])
    write(root, '.projectmap/release.json', dict(schema=1, active='current', profiles={
        'current':dict(version='2', pins={p:h for p,h in pins.items() if p.startswith('new/')}, journeys={'T1':route}),
        'archive':dict(version='1', pins={'old/view.js':pins['old/view.js']})}))
    assert update(root) == 0
    return root


def test_setup_converges_on_first_use_and_retains_notes(tmp_path):
    root = tmp_path / 'clean'
    write(root,'test.py','def value(): return 42\n')
    call(root,'setup')
    assert main(['map','--root',str(root),'--check']) == 0
    assert json.loads(call(root,'verify'))['ok']
    text = (root/'docs/PROJECT-MAP.md').read_text(encoding='utf8')
    write(root,'docs/PROJECT-MAP.md','Ручная запись\n'+text)
    assert not verify(root)['ok']
    assert update(root) == 0
    assert (root/'docs/PROJECT-MAP.md').read_text(encoding='utf8').startswith('Ручная запись')
    assert verify(root)['ok']
    assert not verify(root,complete=True)['ok']


def test_missing_index_readonly(tmp_path):
    assert not verify(tmp_path)['ok']
    assert main(['map','--root',str(tmp_path),'--check']) != 0
    assert not (tmp_path/'.projectmap/out/graph.json').exists()


def test_strict_cover_is_not_fresh(project):
    write(project,'new/late.py','def late(): return 3\n')
    assert main(['check','--root',str(project),'--only','files','--strict']) == 0
    assert verify(project)['ok']  # unpinned additions are outside the active graph
    target=project/'new/panel.py'
    target.write_bytes(target.read_bytes()+b'# drift\n')
    result=json.loads(call(project,'verify',rc=1))
    assert not result['ok'] and result['changes']['modified']==['new/panel.py']
    assert 'new/late.py' not in detect_changes(graph(project),{})


def test_same_size_same_mtime_and_deleted(project):
    target=project/'new/view.js'
    old=target.stat()
    raw=target.read_bytes();changed=raw.replace(b'runNow',b'runNew')
    assert len(raw)==len(changed) and raw!=changed
    target.write_bytes(changed)
    os.utime(target, ns=(old.st_atime_ns,old.st_mtime_ns))
    (project/'new/test_panel.py').unlink()
    state=verify(project)
    assert not state['ok']
    assert state['changes']['modified']==['new/view.js']
    assert state['changes']['removed']==['new/test_panel.py']


@pytest.mark.parametrize('artifact',['map.html','graph.json','verified.json'])
def test_output_integrity(project, artifact):
    target=project/'.projectmap/out'/artifact
    if artifact=='verified.json':
        target.unlink()
    else:
        with target.open('ab') as stream:
            stream.write(b' ')
    assert not verify(project)['ok']


def test_exclusions_and_content_checks(project):
    for path in ('cache/stuff.json','.projectmap/private-sessions/a.txt','.env','.codex/config.toml'):
        write(project,path,'hidden')
    assert verify(project)['ok']
    write(project,'new/view.js','function x(){}\n')
    with pytest.raises(ValueError,match='Active profile source differs'):
        release_context(graph(project),{})
    assert not verify(project)['ok']
    assert update(project) != 0


def test_config_drift_and_missing_step(project):
    manifest=project/'.projectmap/release.json'
    obj=json.loads(manifest.read_text(encoding='utf8'))
    obj['profiles']['current']['journeys']['T1']['steps']=['old/view.js::runNow']
    write(project,'.projectmap/release.json',obj)
    assert not verify(project)['ok']  # authority stamp fails before a cross-scope diff
    assert update(project) != 0
    assert not verify(project)['ok']


def test_browser_to_handler_and_conservative_impact(project):
    g=graph(project)
    route=json.loads(release_context(g,{'journey':'T1'}))['route']
    proof = route['links'][0]['static_evidence'][0]
    assert not proof['inferred']
    assert [edge['relation'] for edge in proof['edges']] == ['calls_api','handles']
    assert route['steps'][1]['language']=='py'
    flow=trace_flow(g,dict(query='new/view.js::runNow',target='new/panel.py::Panel.write'))
    assert 'POST /notes' in flow and 'new/panel.py' in flow
    r=json.loads(release_impact(g,dict(query='new/panel.py::Panel.write')))
    assert r['graph_distance']['new/view.js']==1
    assert 'old/view.js' not in r['graph_distance']
    assert r['declared_journeys']['T1']['tests']==['new/test_panel.py']
    assert not r['tests_executed']


def test_qualified_sources_across_languages(project):
    g=graph(project)
    for symbol in ('new/Client.cs::Read','new/codec.cpp::read_video','new/engine.rs::measure',
                   'new/panel.py::Panel.write','new/view.js::runNow'):
        assert 'return' in get_symbol_source(g,{'query':symbol}) or symbol.endswith('::measure')
    profile=read_model(project,g.data)['profiles']['archive']
    with pytest.raises(ValueError):
        get_symbol_source(scoped_graph(g,profile),{'query':'new/view.js::runNow'})


def test_portable_stdio_and_no_cross_profile_fallback(project):
    meta={'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{}}
    def invoke(name, **args):
        return ('tools/call',dict(name=name,arguments=args,_meta=meta))
    calls=[('server/discover',dict(_meta=meta)),('tools/list',dict(_meta=meta)),
           invoke('task_context',query='Как создать запись?',max_tokens=128),
           invoke('task_context',query='oldOnly',mode='lexical'),
           invoke('task_context',query='oldOnly',mode='lexical',profile='archive'),
           invoke('verify_map'), invoke('release_context',journey='T1'),
           invoke('release_impact',query='new/panel.py'),invoke('release_context',profile='unknown'),
           invoke('get_symbol_source',profile='archive',query='new/view.js::runNow')]
    stream=''.join(json.dumps(dict(jsonrpc='2.0',id=i,method=m,params=p))+'\n' for i,(m,p) in enumerate(calls))
    results=[json.loads(line)['result'] for line in call(project,'mcp',data=stream).splitlines()]
    assert len(results)==len(calls)
    assert {'verify_map','release_context','release_impact'} <= {t['name'] for t in results[1]['tools']}
    text=lambda i:results[i]['content'][0]['text']
    assert 'new/view.js' in text(2) and 'T1' in text(2)
    assert 'old/view.js' not in text(3) and 'old/view.js' not in text(4) and results[4]['isError']
    assert json.loads(text(5))['ok']
    assert json.loads(text(6))['version']=='2'
    assert 'T1' in json.loads(text(7))['declared_journeys']
    assert all(r['isError'] for r in results[8:])


def test_real_git_untracked_and_direct_hook_handlers(tmp_path):
    def git(*args):
        subprocess.run(['git','-C',str(tmp_path),*args],check=True,capture_output=True)
    git('init')
    write(tmp_path,'src/item.py','def item(): return 22\n')
    write(tmp_path,'.projectmap/config.yaml','map:\n  files: [docs/PROJECT-MAP.md]\n')
    write(tmp_path,'.gitignore','.projectmap/out/\ncache/\n')
    write(tmp_path,'.projectmap/private-terms.txt','sample_marker_hidden\n')
    git('add','src/item.py')
    msg=write(tmp_path,'msg.txt','test')
    assert hooks.run_commit_msg(tmp_path,msg)==1
    assert hooks.run_pre_commit(tmp_path)==0
    assert update(tmp_path)==0
    git('add','docs/PROJECT-MAP.md')
    assert hooks.run_commit_msg(tmp_path,msg)==0
    write(tmp_path,'src/item.py','def item(): return "sample_marker_hidden"\n')
    git('add','src/item.py')
    assert hooks.run_pre_commit(tmp_path)==1
    write(tmp_path,'cache/a','omitted')
    write(tmp_path,'src/later.py','def later(): return 12\n')
    assert verify(tmp_path)['changes']['added']==['src/later.py']


@pytest.mark.parametrize('mutation',['value','state','outcome','missing','extra','suite','same','both_wrong','equal'])
def test_recorded_comparison(tmp_path,mutation):
    obs=dict(outcome='return',value=1,state='ok')
    suite=write(tmp_path,'suite.json',dict(schema=1,contract='read',cases={'a':dict(input='x',expected=obs)}))
    def record(role, row):
        return dict(schema=1,implementation=role,build_sha256=hashlib.sha256(role.encode()).hexdigest(),
                    suite_sha256=sha(suite),results={'a':row})
    ref=record('old',obs.copy())
    cand=record('new',obs.copy())
    if mutation=='missing': cand['results'].clear()
    if mutation=='extra': cand['results']['b']=obs
    if mutation=='suite': cand['suite_sha256']='a'*64
    if mutation=='same': cand['build_sha256']=ref['build_sha256']
    if mutation=='both_wrong':
        ref['results']['a']['value']=cand['results']['a']['value']=0
    if mutation in obs: cand['results']['a'][mutation]={'value':True,'outcome':'error','state':'error'}[mutation]
    write(tmp_path,'ref.json',ref)
    write(tmp_path,'cand.json',cand)
    if mutation in ('missing','extra','suite','same'):
        with pytest.raises(ValueError):
            compare(tmp_path,'suite.json','ref.json','cand.json')
    else:
        result=compare(tmp_path,'suite.json','ref.json','cand.json')
        assert result['ok']==(mutation=='equal')
        if mutation=='both_wrong': assert len(result['failures'][0]['violates_expected'])==2


def test_packaged_comparison_and_cli(tmp_path):
    import shutil
    root = tmp_path / 'demo'
    shutil.copytree(TOOL.parent / 'examples/comparison', root)
    args = ('compare','--suite','suite.json','--reference','reference.json','--candidate','candidate.json')
    data = json.loads(call(root,*args))
    assert data['cases'] == 3 and data['builds_verified'] and data['ok']
    obj = json.loads((root/'candidate.json').read_text(encoding='utf8'))
    obj['results']['empty']['value'] = 1
    write(root,'candidate.json',obj)
    assert json.loads(call(root,*args,rc=1))['failures'][0]['case'] == 'empty'
    write(root,'candidate.py','changed')
    with pytest.raises(ValueError,match='Хеш'):
        compare(root,'suite.json','reference.json','candidate.json')


def test_mixed_profiles_keep_route_identity(project):
    from projectmap.mcp_server import tool_impact
    g=graph(project)
    profile=read_model(project,g.data)['profiles']['current']
    evidence=tool_impact(scoped_graph(g,profile),dict(query='new/panel.py'))
    assert 'new/view.js' in evidence and 'T1' in evidence and 'new/test_panel.py' in evidence


def test_stale_route_removed_but_notes_retained(tmp_path):
    write(tmp_path,'api.py',"from aiohttp import web\ndef a(req): return 1\nr=[web.get('/gone',a)]\n")
    write(tmp_path,'docs/PROJECT-MAP.md','# Notes\n\nRetain this note.\n')
    assert update(tmp_path)==0
    file=tmp_path/'docs/PROJECT-MAP.md'
    assert 'GET /gone' in file.read_text(encoding='utf8')
    write(tmp_path,'api.py','def a(req): return 1\n')
    assert update(tmp_path)==0
    assert 'GET /gone' not in file.read_text(encoding='utf8')
    assert 'Retain this note.' in file.read_text(encoding='utf8')


def test_malformed_artifact_fails_closed(project):
    write(project,'.projectmap/out/graph.json','truncated')
    assert not verify(project)['ok']


def test_complete_example(tmp_path,monkeypatch):
    import shutil
    root=tmp_path/'versioned'
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL.parent/'assets/grammars'))
    shutil.copytree(TOOL.parent/'examples/versioned',root)
    assert update(root)==0
    assert verify(root,complete=True)['ok']
    out=call(root,'call','task_context','--profile','current','--max-tokens','128','--query','Как открыть список?')
    assert 'src/page.js' in out and 'C01' in out and 'old/page.js' not in out
    out=call(root,'call','trace_flow','--profile','current','--query','openList','--target','Catalog.list_items')
    assert 'GET /items' in out and 'src/api.py' in out
