"""S3 public protocol and offline failure controls; actual subprocesses."""
import json,os,subprocess,sys
from pathlib import Path
import pytest
from projectmap import grammars
from projectmap.mcp_server import _valid

KIT=Path(__file__).resolve().parents[1]

def command(root,*args,env=None,data=None):
    return subprocess.run([sys.executable,'-B','-X','utf8',str(KIT/'map.py'),args[0],'--root',str(root),*args[1:]],env=env,capture_output=True,encoding='utf8',input=data,timeout=60)

def rpc(root,flags,calls,env):
    data=''.join(json.dumps({'jsonrpc':'2.0','id':i,'method':m,'params':p})+'\n' for i,(m,p) in enumerate(calls,1))
    r=command(root,'mcp','--no-models',*flags,env=env,data=data);assert r.returncode==0,(r.stdout,r.stderr)
    return [json.loads(line) for line in r.stdout.splitlines()]

def test_invalid_extra_and_nested_argument_rejected_no_build(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'a.py').write_text('def f(): return 42\n',encoding='utf8');env=dict(os.environ,PROJECTMAP_NO_MODELS='1')
    native=[('tools/list',{}),('tools/call',{'name':'get_symbol_source','arguments':{'query':'f','nonsense':True}}),('tools/call',{'name':'get_symbol_source','arguments':{'query':1}}),('tools/call',{'name':'agent_handoff','arguments':{'note_refs':[{'kind':'decision','path':'x.md','line':1,'sha256':'bad'}]}}),('tools/call',{'name':'missing','arguments':{}})]
    rows=rpc(root,[],native,env);assert rows[0]['result']['tools'][0]['inputSchema']['additionalProperties'] is False
    assert all(r['error']['code']==-32602 for r in rows[1:4]) and rows[4]['result']['isError']
    compact=rpc(root,['--compact-catalog'],[('tools/call',{'name':'tool_invoke','arguments':{'name':'get_symbol_source','arguments':{'query':'f','nonsense':True}}})],env)
    assert compact[0]['error']['code']==-32602
    cli=command(root,'call','--no-models','verify_map','--args',json.dumps({'complete':'yes'}),env=env);assert cli.returncode==2
    cli=command(root,'call','--no-models','get_symbol_source','--query','f','--args',json.dumps({'nonsense':True}),env=env);assert cli.returncode==2
    assert not (root/'.projectmap').exists()
    r=command(root,'setup','--no-models',env=env);assert r.returncode==0,(r.stdout,r.stderr)
    direct=rpc(root,[],[('tools/call',{'name':'get_symbol_source','arguments':{'query':'f'}})],env)
    via=rpc(root,['--compact-catalog'],[('tools/call',{'name':'tool_invoke','arguments':{'name':'get_symbol_source','arguments':{'query':'f'}}})],env)
    assert direct[0]['result']==via[0]['result'] and 'return 42' in direct[0]['result']['content'][0]['text']


def test_offline_missing_grammar_never_loads(monkeypatch,tmp_path):
    class Pack:
        class PackConfig:
            def __init__(self,**kwargs):pass
        def configure(self,*args):pass
        def downloaded_languages(self):return []
        def download(self,*args):raise AssertionError('download forbidden')
        def get_parser(self,*args):raise AssertionError('parser must not trigger acquisition')
    monkeypatch.setattr(grammars,'_pack',lambda:Pack());monkeypatch.setenv('PROJECTMAP_OFFLINE','1');monkeypatch.setenv('PROJECTMAP_GRAMMARS',str(tmp_path/'cache'))
    status=grammars.ensure(tmp_path,['javascript']);assert not status.ready and 'javascript' in status.failed
    with pytest.raises(grammars.GrammarUnavailable,match='Grammar unavailable offline'):grammars.parser_for(tmp_path,'javascript')


def test_actual_missing_offline_grammar_diagnostic_and_python(tmp_path):
    root=tmp_path/'Проект со скобками (1)';root.mkdir();(root/'a.py').write_text('def f(): return 42\n',encoding='utf8');(root/'ui.js').write_text('function start(){return 1;}\nstart();',encoding='utf8')
    env=dict(os.environ,PROJECTMAP_GRAMMARS=str(tmp_path/'empty-parser-cache'),PROJECTMAP_NO_MODELS='1');env.pop('PROJECTMAP_OFFLINE',None)
    setup=command(root,'setup','--offline',env=env);assert setup.returncode==0,(setup.stdout,setup.stderr)
    r=command(root,'verify',env=env);assert r.returncode==0;report=json.loads(r.stdout);assert report['ok'] and report['parsing']['status']=='partial' and report['parsing']['missing_offline_grammars']==1 and 'retry update' in report['parsing']['next']
    r=command(root,'call','--offline','get_symbol_source','--query','f',env=env);assert r.returncode==0 and 'return 42' in r.stdout
    report=command(root,'maintain','--offline',env=env);assert report.returncode==0 and json.loads(report.stdout)['parsing']['missing_offline_grammars']==1
    graph=json.loads((root/'.projectmap/out/graph.json').read_bytes());assert not any(n.get('path')=='ui.js' and n['kind']=='symbol' and n.get('label')=='start' for n in graph['nodes'])
    old=(root/'ui.js').read_bytes();prepared=os.environ.get('PROJECTMAP_GRAMMARS')
    if prepared and (Path(prepared)/'tree-sitter-language-pack').exists():
        import shutil
        shutil.copytree(prepared,tmp_path/'prepared');env['PROJECTMAP_GRAMMARS']=str(tmp_path/'prepared')
        r=command(root,'update','--offline',env=env);assert r.returncode==0,(r.stdout,r.stderr)
        assert json.loads(r.stdout.splitlines()[-1])['parsing']['missing_offline_grammars']==0
        r=command(root,'call','--offline','get_symbol_source','--query','start',env=env);assert r.returncode==0 and 'function start' in r.stdout
        assert (root/'ui.js').read_bytes()==old


def test_grammar_revision_without_source_change(tmp_path):
    import shutil
    prepared=os.environ.get('PROJECTMAP_GRAMMARS')
    if not prepared or not (Path(prepared)/'tree-sitter-language-pack').exists():pytest.skip('Prepared real tree-sitter cache required')
    cache=tmp_path/'cache';shutil.copytree(prepared,cache);root=tmp_path/'app';root.mkdir();js=root/'ui.js';js.write_text('function start(){return 1;}\nstart();',encoding='utf8');old=js.read_bytes()
    env=dict(os.environ,PROJECTMAP_GRAMMARS=str(cache),PROJECTMAP_NO_MODELS='1');r=command(root,'setup','--offline',env=env);assert r.returncode==0,(r.stdout,r.stderr)
    f=next(cache.rglob('*tree_sitter_javascript.*'));f.write_bytes(f.read_bytes()+b'grammar revision control')
    r=command(root,'verify',env=env);assert r.returncode==1 and json.loads(r.stdout)['parsing']['cache_signature']=='changed'
    r=command(root,'maintain','--apply','--offline',env=env);assert r.returncode==0,(r.stdout,r.stderr);result=json.loads(r.stdout);assert result['applied'] and result['after']['parsing']['cache_signature']=='current' and result['after']['parsing']['status']=='no_reported_errors'
    assert js.read_bytes()==old


def test_actual_stdio_cancel_then_new_request(tmp_path):
    root=tmp_path/'cancel';root.mkdir()
    for i in range(60):(root/f'mod{i}.py').write_text('\n'.join(f'def fn_{i}_{j}(): return {j}' for j in range(50)),encoding='utf8')
    req=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}},
         {'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'get_symbol_source','arguments':{'query':'fn_0_0'}}},
         {'jsonrpc':'2.0','method':'notifications/cancelled','params':{'requestId':2,'reason':'developer cancellation'}},
         {'jsonrpc':'2.0','id':3,'method':'ping','params':{}},
         {'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'agent_start','arguments':{}}}]
    r=command(root,'mcp','--offline',data='\n'.join(map(json.dumps,req))+'\n');assert r.returncode==0,(r.stdout,r.stderr)
    rows=[json.loads(line) for line in r.stdout.splitlines()];assert [x['id'] for x in rows]==[1,3,4],rows
    assert not (root/'.projectmap/out/graph.json').exists()
    # Separate restart is not affected by the previous cancellation ID.
    v=rpc(root,[],[('ping',{}),('ping',{})],dict(os.environ,PROJECTMAP_NO_MODELS='1'));assert [x['id'] for x in v]==[1,2]


def test_controlled_inflight_cancellation(tmp_path):
    import time
    root=tmp_path/'inflight';root.mkdir();marker=root/'entered'
    code='''import sys,time
from pathlib import Path
from projectmap import mcp_server as M
from projectmap.cancellation import checkpoint
root=Path(sys.argv[1])
def controlled(g,args):
    (root/'entered').write_text('entered')
    for _ in range(400):
        checkpoint();time.sleep(.01)
    return 'must not finish'
controlled.independent_read=True
M.HANDLERS['search']=controlled
M.serve(root,root/'graph.json')
'''
    env=dict(os.environ,PYTHONPATH=os.pathsep.join([str(KIT),os.getenv('PYTHONPATH','')]),PROJECTMAP_NO_MODELS='1')
    proc=subprocess.Popen([sys.executable,'-B','-X','utf8','-c',code,str(root)],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf8')
    try:
        proc.stdin.write(json.dumps({'jsonrpc':'2.0','id':5,'method':'tools/call','params':{'name':'search','arguments':{'query':'any'}}})+'\n');proc.stdin.flush()
        until=time.monotonic()+10
        while not marker.exists() and proc.poll() is None and time.monotonic()<until:time.sleep(.02)
        assert marker.exists(),'actual worker never entered controlled handler'
        start=time.monotonic();req=[{'jsonrpc':'2.0','method':'notifications/cancelled','params':{'requestId':5}},{'jsonrpc':'2.0','id':6,'method':'ping','params':{}}]
        proc.stdin.write('\n'.join(map(json.dumps,req))+'\n');proc.stdin.flush();proc.stdin.close();proc.stdin=None
        stdout,stderr=proc.communicate(timeout=10);elapsed=time.monotonic()-start
        assert proc.returncode==0,(stdout,stderr);assert [json.loads(x)['id'] for x in stdout.splitlines()]==[6] and elapsed<3,(stdout,elapsed)
    finally:
        if proc.poll() is None:proc.kill();proc.wait()
