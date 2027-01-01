import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
import tomli
from projectmap.journal import Journal

BASE = Path(__file__).resolve().parents[1]
def run(root,*args,data=''):
    p=subprocess.run([sys.executable,'-B','-X','utf8',str(BASE/'map.py'),*args,'--root',str(root)],
                     cwd=root,input=data,text=True,encoding='utf8',capture_output=True,timeout=60)
    assert p.returncode==0,(p.stdout,p.stderr)
    return p.stdout

def create(folder,root):
    key=str(uuid.uuid4())
    path=folder/(key+'.jsonl')
    path.write_text(json.dumps(dict(type='session_meta',payload=dict(id=key,cwd=str(root))))+'\n',encoding='utf8')
    return key,path

def append(path,role,text,phase=None):
    kind='input_text' if role=='user' else 'output_text'
    p=dict(type='message',role=role,phase=phase,content=[dict(type=kind,text=text)])
    with path.open('a',encoding='utf8') as f:
        f.write(json.dumps(dict(type='response_item',timestamp='2026-01-01T10:00:00Z',payload=p))+'\n')

def rpc(root,flags,*calls):
    data=''.join(json.dumps(dict(jsonrpc='2.0',id=i+1,method=m,params=params))+'\n' for i,(m,params) in enumerate(calls))
    results=[json.loads(line)['result'] for line in run(root,'mcp',*flags,data=data).splitlines()]
    assert len(results)==len(calls)
    assert not any(row.get('isError') for row in results),results
    return results

def test_independent_agents(tmp_path,monkeypatch):
    root=tmp_path/'Склад 1'
    root.mkdir()
    (root/'shop.py').write_text('def цена(x):\n    return x * 2\n',encoding='utf8')
    (root/'.env').write_text('PRIVATE=abc')
    monkeypatch.setenv('CODEX_HOME',str(tmp_path))
    sessions=tmp_path/'sessions'
    sessions.mkdir()
    key,path=create(sessions,root)
    append(path,'user','private-marker token=secret99')
    append(path,'assistant','intermediate','commentary')
    append(path,'developer','secret')
    append(create(sessions,tmp_path)[1],'user','unrelated')
    from projectmap.launcher import PORTABLE
    config_args=[]
    if not PORTABLE:
        # Source-only CI exercises the installed launcher with the actual wheel
        # of this version, never a fake PyPI fallback or a missing artifact.
        wheel=os.environ.get('PROJECTMAP_TEST_WHEEL')
        if not wheel:
            folder=tmp_path/'wheel';folder.mkdir()
            built=subprocess.run([sys.executable,'-m','pip','wheel','--no-deps','--no-build-isolation',str(BASE),'-w',str(folder)],
                                 capture_output=True,text=True,encoding='utf8',timeout=120)
            assert built.returncode==0,built.stderr
            wheel=str(next(folder.glob('projectmap-*.whl')))
        config_args=['--uvx-from',wheel]
    for _ in range(2):
        run(root,'setup','--install-mcp','--agent-guide','--codex',*config_args)
    assert (root/'AGENTS.md').read_text(encoding='utf8').count('<!-- MAP_PR_AI -->')==1
    assert '--codex' in tomli.loads((root/'.codex/config.toml').read_text(encoding='utf8'))['mcp_servers']['map_pr_ai']['args']
    append(path,'assistant','decision','final_answer')
    meta={'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{}}
    def call(name,**args):
        return ('tools/call',dict(name=name,arguments=args))
    results=rpc(root,['--codex'],('initialize',dict(protocolVersion='2025-11-25')),('server/discover',dict(_meta=meta)),
                ('tools/list',dict(_meta=meta)),call('sessions'),call('session_read',query=key),call('get_symbol_source',query='цена'))
    assert results[0]['protocolVersion']=='2025-11-25' and results[1]['supportedVersions']==['2026-07-28']
    def content(row):
        return row['content'][0]['text']
    assert len(json.loads(content(results[3])))==1
    messages=json.loads(content(results[4]))['messages']
    assert [r['text'] for r in messages]==['private-marker token=[hidden]','decision']
    assert 'return x * 2' in content(results[5])
    assert 'decision' in content(rpc(root,['--history'],call('session_read',query=key,offset=1))[0])
    assert 'session_read' not in str(rpc(root,[],('tools/list',{})))
    for file in ['graph.json','map.html']:
        data=(root/'.projectmap/out'/file).read_text(encoding='utf8')
        assert all(t not in data for t in ['private-marker','private-sessions/','.codex/config.toml','".env"'])

def test_stop_at_changed_root(tmp_path,monkeypatch):
    root=tmp_path/'project'
    root.mkdir()
    monkeypatch.setenv('CODEX_HOME',str(tmp_path))
    sessions=tmp_path/'sessions'
    sessions.mkdir()
    key,path=create(sessions,root)
    append(path,'user','start')
    with path.open('a') as f:
        f.write(json.dumps(dict(type='turn_context',payload=dict(cwd=str(tmp_path))))+'\n')
    append(path,'user','foreign')
    assert Journal(root).sync()==0
    assert Journal(root,True).sync()==1
    assert Journal(root,True).sync()==0
    assert Journal(root).load(key)[0]['text']=='start'
