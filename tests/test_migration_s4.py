"""S4: unknown explicit schema must never be treated as a rebuildable cache."""
import json,os,subprocess,sys
from pathlib import Path
import pytest
from projectmap.schema import validate_graph

KIT=Path(__file__).resolve().parents[1]

def command(root,*args,data=None):
    return subprocess.run([sys.executable,'-B','-X','utf8',str(KIT/'map.py'),args[0],'--root',str(root),*args[1:]],env=dict(os.environ,PROJECTMAP_NO_MODELS='1'),capture_output=True,encoding='utf8',input=data,timeout=60)

def inventory(root):
    return {p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}

@pytest.mark.parametrize('version',['999.0',None,1])
def test_unknown_graph_schema_refuses_before_writes(tmp_path,version):
    root=tmp_path/'app';root.mkdir();(root/'a.py').write_text('def f(): return 42\n',encoding='utf8')
    r=command(root,'setup','--offline');assert r.returncode==0,(r.stdout,r.stderr)
    graph=root/'.projectmap/out/graph.json';obj=json.loads(graph.read_bytes());obj['version']=version;graph.write_text(json.dumps(obj),encoding='utf8')
    assert any(p.severity=='error' and 'Unsupported graph schema' in p.message for p in validate_graph(obj))
    before=inventory(root)
    for args in [('verify',),('update','--offline'),('update','--offline','--full'),('index',),('setup','--offline')]:
        r=command(root,*args);assert r.returncode!=0 and 'Unsupported graph schema' in r.stdout+r.stderr,(args,r.returncode,r.stdout,r.stderr)
        assert inventory(root)==before,args
    req=json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'get_symbol_source','arguments':{'query':'f'}}})+'\n'
    r=command(root,'mcp','--offline',data=req);row=json.loads(r.stdout);assert row.get('error') or row['result']['isError'];assert inventory(root)==before
