import json
from pathlib import Path
import unittest
from unittest.mock import patch
from projectmap import brief


class ReturnContext(unittest.TestCase):
    def view(self, task='example', structure='current', pending=0, **extra):
        layer=dict(eligible=6, verified=6-pending, pending=pending)
        enrichment=dict(state='partial' if pending else 'annotation_fingerprints_match',
                        layers={'descriptions':layer})
        raw=dict(maintenance=dict(structure=structure,enrichment=enrichment),
                 continuation=dict(task=task,stage='handoff_only',handoff=dict(
                     advisory=True,summary='saved',next='check')))
        args=dict(mode='return',max_tokens=1024,**extra)
        with patch.object(brief,'counter',return_value=lambda s:len(s.encode())):
            text=brief.render(Path.cwd(),'agent_start',args,raw)
        self.assertLessEqual(len(text.encode()),1024)
        return json.loads(text)

    def test_return_without_prior(self):
        a=self.view()
        self.assertEqual(a['sections']['handoff'][0]['next'],'check')
        self.assertEqual(a['state']['maintenance']['enrich_action'],'skip')
        self.assertFalse(a['release_authorized'])
        self.assertEqual(self.view(),a)
        self.assertEqual(self.view(since=a['receipt'])['view'],'unchanged')

    def test_change_and_task_isolation(self):
        r=self.view()['receipt']
        b=self.view(since=r,pending=2)
        self.assertNotEqual(b['view'],'unchanged')
        self.assertEqual(b['state']['maintenance']['enrich_action'],'check_worker_before_resume')
        self.assertEqual(self.view(task='other',since=r)['view'],'brief')

    def test_stale(self):
        m=self.view(structure='stale')['state']['maintenance']
        self.assertNotIn('layers',m)
        self.assertNotIn('enrich_action',m)


import os
import shutil
import subprocess
import sys
import pytest
from projectmap import codex_return, workflow
from projectmap.freshness import update
from projectmap.mcp_server import Graph

TOOL=Path(__file__).resolve().parents[1]

@pytest.fixture
def actual(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_NO_MODELS','1')
    # Preserve the verified tokenizer supplied by a source-only CI runner.
    if not os.getenv('TIKTOKEN_CACHE_DIR') and (TOOL/'assets/tokenizer').is_dir():
        monkeypatch.setenv('TIKTOKEN_CACHE_DIR',str(TOOL/'assets/tokenizer'))
    root=shutil.copytree(TOOL/'examples/continuity',tmp_path/'project')
    assert update(root)==0
    g=Graph(root,root/'.projectmap/out/graph.json',lazy=True)
    workflow.dispatch('task_prepare',g,dict(task='RESTORE',paths=['main.py']),save=True)
    workflow.dispatch('agent_handoff',g,dict(task='RESTORE',summary='Saved real state',next='Inspect main.py'),save=True)
    return root


@pytest.mark.parametrize('unit',['o200k_base','bytes'])
def test_fresh_mcp_process_and_receipt(actual,unit):
    from projectmap.budget import counter
    if unit=='o200k_base' and counter(actual)('Hello world')!=2:
        pytest.skip('no verified tokenizer vocabulary supplied')
    def call(args):
        data=[dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-11-25',capabilities={},clientInfo=dict(name='test',version='1'))),
              dict(jsonrpc='2.0',method='notifications/initialized'),
              dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name='agent_start',arguments=args))]
        env=dict(os.environ,PYTHONPATH=str(TOOL),PYTHONDONTWRITEBYTECODE='1')
        if unit=='bytes':env['TIKTOKEN_CACHE_DIR']=str(actual.parent/'deliberately-missing-vocabulary')
        p=subprocess.run([sys.executable,'-B','-X','utf8','-m','projectmap.launcher','mcp','--root',str(actual),'--offline','--no-models'],
                         input=''.join(json.dumps(x)+'\n' for x in data),encoding='utf8',capture_output=True,check=True,timeout=60,env=env)
        result=next(json.loads(line)['result'] for line in p.stdout.splitlines() if json.loads(line).get('id')==2)
        assert not result['isError'],result
        return json.loads(result['content'][0]['text'])
    args=dict(mode='return',task='RESTORE',max_tokens=1024 if unit=='o200k_base' else 4096)
    first=call(args)
    assert first['unit']==unit
    if unit=='bytes':
        assert len(json.dumps(first,ensure_ascii=False,separators=(',',':')).encode('utf8'))<=4096
        small=call(dict(args,max_tokens=384))
        assert small['unit']=='bytes' and small['partial'] and not small['release_authorized']
        assert small['view']=='details_required' or small.get('omitted')
    assert first['state']['task']=='RESTORE' and first['sections']['handoff'][0]['next']=='Inspect main.py'
    assert call(args)==first  # independent OS process, no retained local response
    second=call(dict(args,since=first['receipt']))
    assert second['view']=='unchanged' and not second['release_authorized']
    g=Graph(actual,actual/'.projectmap/out/graph.json',lazy=True)
    workflow.dispatch('agent_handoff',g,dict(task='RESTORE',summary='Changed saved state',next='Check implementation'),save=True)
    changed=call(dict(args,since=first['receipt']))
    assert changed['view']=='delta' and changed['sections']['handoff'][0]['next']=='Check implementation'
    assert not changed['release_authorized']


def test_return_refuses_explicit_scope(actual):
    g=Graph(actual,actual/'.projectmap/out/graph.json',lazy=True)
    for arg in (dict(profile='private'),dict(paths=['main.py'])):
        with pytest.raises(ValueError):workflow.dispatch('agent_start',g,dict(mode='return',**arg))


def test_hook_lifecycle_and_dedup(tmp_path,monkeypatch):
    root=tmp_path/'project';root.mkdir();(root/'.projectmap').mkdir();(root/'.projectmap/config.yaml').write_text('{}','utf8')
    calls=[]
    monkeypatch.setattr(codex_return,'authority',lambda _:None)
    def fake(*args):calls.append(args);return dict(view='brief',release_authorized=False,state=dict(task='one'))
    start=dict(cwd=str(root),session_id='session',hook_event_name='SessionStart',source='startup')
    prompt=dict(start,hook_event_name='UserPromptSubmit')
    def run(e,t):return codex_return.recover(root,e,now=t,loader=fake)
    assert run(start,10)['hookSpecificOutput']['hookEventName']=='SessionStart'
    assert run(prompt,11)=={} and len(calls)==1
    assert run(prompt,400)['hookSpecificOutput']['hookEventName']=='UserPromptSubmit'
    assert run(dict(start,source='compact'),401) and len(calls)==3
    assert run(dict(prompt,session_id='other'),402) and len(calls)==4
    assert run(dict(prompt,cwd=str(tmp_path)),403)=={} and len(calls)==4
    m=codex_return.marker(root,'session');m.write_text('{bad','utf8')
    assert run(prompt,404) and len(calls)==5
    assert 'session' not in m.name and 'one' not in m.read_text('utf8')
    monkeypatch.setattr(codex_return,'authority',lambda _:object())
    assert run(prompt,800)=={} and len(calls)==5
    assert run(dict(start,session_id='scoped'),801) and not calls[-1][1]
    assert not codex_return.marker(root,'scoped').exists()


def test_hook_timeout_is_advisory(tmp_path,monkeypatch):
    root=tmp_path.resolve();(root/'.projectmap').mkdir();(root/'.projectmap/config.yaml').write_text('{}','utf8')
    monkeypatch.setattr(codex_return,'authority',lambda _:None)
    def fail(*args):raise subprocess.TimeoutExpired('test',1)
    e=dict(cwd=str(root),session_id='session',hook_event_name='SessionStart',source='resume')
    value=codex_return.recover(root,e,loader=fail)
    assert value['hookSpecificOutput']['additionalContext']==codex_return.HINT
    assert not codex_return.marker(root,'session').exists()



def test_legacy_unverified_return_no_inventory(tmp_path,monkeypatch):
    def fail(*args,**kw):raise AssertionError('Do not scan an unverified legacy index')
    monkeypatch.setattr(workflow,'health',lambda _:dict(ok=False,status='unverified'))
    monkeypatch.setattr(workflow,'discover',fail)
    g=Graph(tmp_path,tmp_path/'graph.json',lazy=True)
    a=json.loads(workflow.dispatch('agent_start',g,dict(mode='return',max_tokens=512)))
    assert a['state']['stage']=='verification_required' and a['state']['map']=='unverified'
    assert not a['release_authorized'] and 'handoff' not in a['sections']


def test_git_inventory_prunes_literal_only(tmp_path):
    from projectmap.config import Config
    from projectmap.context import git_inventory_excludes,tracked_files
    cfg=Config(ignore=['archive/**','generated/*/out/**','vendor/**','a[b]/**','../escape/**'])
    assert set(git_inventory_excludes(cfg))=={'--exclude=/archive/','--exclude=/vendor/'}
    root=tmp_path;subprocess.run(['git','init','-q',str(root)],check=True)
    for name in ('archive/old.py','vendor/lib.py','src/current.py','generated/x/out/data.py','generated/x/source.py'):
        p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('pass','utf8')
    subprocess.run(['git','-C',str(root),'add','archive/old.py'],check=True)
    assert set(tracked_files(root,config=cfg))=={'src/current.py','generated/x/source.py'}
    assert '--exclude=/Archive/' not in git_inventory_excludes(Config(ignore=['Archive/**']),root)



def test_nul_in_source_does_not_abort_map_or_fake_symbols(tmp_path):
    from projectmap.graphbuf import read_text,decode_source
    from projectmap.config import Config
    from projectmap.build import build_graph
    from projectmap.continuity import inputs
    from projectmap.fact_cache import FactCache
    from projectmap.schema import validate_graph
    root=tmp_path.resolve();(root/'broken.py').write_bytes(b'import os\n'+bytes([0])+b'os.getenv("INVALID")\n')
    (root/'good.py').write_bytes(b'import os\r\ndef valid():\r\n    return os.getenv("DEMO")\r\n')
    cfg=Config(adapters=['env'])
    assert read_text(root,'broken.py') is None
    assert decode_source(b'\xef\xbb\xbfx=1\r\n')=='x=1\n'
    assert decode_source('x=1'.encode('utf-16-le')) is None
    cache=FactCache(root,inputs(root,cfg),{})
    assert cache.read('broken.py') is None
    direct=build_graph(root,cfg,history_limit=0)
    cached=build_graph(root,cfg,history_limit=0,fact_cache=cache)
    for graph in (direct,cached):
        assert not any(p.severity=='error' for p in validate_graph(graph))
        nodes={n['id']:n for n in graph['nodes']}
        assert nodes['file:broken.py']['analysis']['error']
        assert 'sym:good.py::valid' in nodes and 'env:DEMO' in nodes
        assert 'env:INVALID' not in nodes
        assert not any(n.get('path')=='broken.py' and n.get('kind')=='symbol' for n in graph['nodes'])
