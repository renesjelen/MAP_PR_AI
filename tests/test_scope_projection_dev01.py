"""Developer scope controls. Synthetic fixture, no real user sources/models."""
import hashlib,json
from pathlib import Path
import pytest
from projectmap.freshness import update,verify,sha,RECEIPT,HTML,ATLAS
from projectmap.config import DEFAULT_GRAPH
from projectmap.mcp_server import Graph,handle
from projectmap.cli import main
from projectmap.primary_update import PRIMARY_STORE,QUARANTINE

MARKER='DENIED_UNIQUE_SCOPE_SENTINEL_49D2'
DENIED='internal/old_feature.py'
ALLOWED='app/service.py'


def put(root,name,body):
    p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(body,encoding='utf8');return p


def manifest(root,active,profiles):
    put(root,'.projectmap/release.json',json.dumps({'schema':1,'active':active,'profiles':profiles}))


def rpc(g,name,**arguments):
    return handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':arguments}},g)['result']


def visible(root):
    return [root/DEFAULT_GRAPH,root/HTML,root/ATLAS,root/'docs/PROJECT-MAP.md',root/RECEIPT,
            *sorted((root/PRIMARY_STORE).glob('*.json'))]


def snapshot(root,label):
    report=[]
    for p in visible(root):
        if p.is_file():
            raw=p.read_bytes()
            report.append({'artifact':p.relative_to(root).as_posix(),'sha256':hashlib.sha256(raw).hexdigest(),
                           'denied_path_occurrences':raw.count(DENIED.encode()),'denied_marker_occurrences':raw.count(MARKER.encode())})
    (root.parent/(label+'.json')).write_text(json.dumps(report,indent=2),encoding='utf8')


def assert_nodisclosure(root):
    for p in visible(root):
        if p.is_file():
            raw=p.read_text('utf8')
            assert DENIED not in raw and MARKER not in raw,(str(p),raw[:100])


def scenario(tmp_path):
    root=tmp_path/'workspace';root.mkdir()
    public=put(root,ALLOWED,'def usable_entry():\n    return 17\n')
    denied=put(root,DENIED,'def '+MARKER+'():\n    return 23\n')
    profiles={'wide':{'version':'one','pins':{ALLOWED:sha(public),DENIED:sha(denied)}},
              'limited':{'version':'two','pins':{ALLOWED:sha(public)}}}
    manifest(root,'wide',profiles)
    assert update(root)==0
    assert DENIED in (root/DEFAULT_GRAPH).read_text('utf8')
    snapshot(root,'wide-before')
    return root,public,denied,profiles


def test_scope_switch_no_denied_source_open(tmp_path,monkeypatch):
    root,public,denied,profiles=scenario(tmp_path)
    g=Graph(root,root/DEFAULT_GRAPH)
    assert DENIED in json.dumps(rpc(g,'search',query=MARKER))
    # Authored free prose is retained privately, not copied into new public map.
    md=root/'docs/PROJECT-MAP.md'
    md.write_text(md.read_text('utf8')+'\n'+MARKER+' '+DENIED+'\n',encoding='utf8')
    manifest(root,'limited',profiles)
    assert rpc(g,'search',query=MARKER)['isError']
    accesses=[];base=Path.open
    def monitored(self,*a,**kw):
        if self==denied:
            accesses.append(str(self));raise AssertionError('Denied source open')
        return base(self,*a,**kw)
    monkeypatch.setattr(Path,'open',monitored)
    # Same raw low-level entry class as the sealed failed supplement.
    assert main(['index','--root',str(root),'--no-metrics','--history-limit','0'])==0
    assert verify(root)['ok']
    graph=json.loads((root/DEFAULT_GRAPH).read_text('utf8'))
    assert {n['path'] for n in graph['nodes'] if n['kind']=='file'}=={ALLOWED}
    assert graph['source']['authority']['active']=='limited'
    assert_nodisclosure(root)
    snapshot(root,'narrow-raw-index')
    for name,args in [('search',{'query':MARKER}),('file',{'query':DENIED}),('impact',{'query':ALLOWED}),('get_symbol_source',{'query':DENIED+'::'+MARKER})]:
        out=json.dumps(rpc(g,name,**args))
        assert DENIED not in out and MARKER not in out,(name,out)
    assert rpc(g,'search',query='usable_entry')['isError'] is False
    assert ALLOWED in json.dumps(rpc(g,'search',query='usable_entry'))
    assert not rpc(g,'search',query='usable_entry',profile='limited')['isError']
    assert rpc(g,'search',query='usable_entry',profile='wide')['isError']
    # An incremental generation after permitted source edit must create an
    # actual active facts cache, not pass merely because raw full index had none.
    public.write_text('def usable_entry():\n    return 18\n',encoding='utf8')
    profiles['limited']['pins'][ALLOWED]=sha(public)
    profiles['wide']['pins'][ALLOWED]=sha(public)
    manifest(root,'limited',profiles)
    assert update(root)==0
    assert list((root/PRIMARY_STORE).glob('[ab].json'))
    assert_nodisclosure(root)
    snapshot(root,'narrow-incremental')
    assert not accesses
    history=root/QUARANTINE
    assert any(MARKER.encode() in p.read_bytes() for p in history.glob('*.bin'))
    # Owner explicitly restores active authority; fresh verification required.
    monkeypatch.setattr(Path,'open',base)
    manifest(root,'wide',profiles)
    assert rpc(g,'search',query=MARKER)['isError']
    assert update(root)==0
    assert DENIED in json.dumps(rpc(g,'search',query=MARKER))


def test_failed_narrow_never_republishes_prior_wider_graph(tmp_path,monkeypatch):
    root,public,denied,profiles=scenario(tmp_path)
    g=Graph(root,root/DEFAULT_GRAPH)
    manifest(root,'limited',profiles)
    from projectmap import primary_update
    original=primary_update.build_graph
    def fault(*args,**kwargs):raise ValueError('injected narrow build fault')
    monkeypatch.setattr(primary_update,'build_graph',fault)
    with pytest.raises(ValueError,match='injected'):
        update(root)
    assert rpc(g,'search',query=MARKER)['isError']
    assert_nodisclosure(root)
    snapshot(root,'narrow-failed')
    monkeypatch.setattr(primary_update,'build_graph',original)
    assert update(root)==0
    assert_nodisclosure(root)


def test_unscoped_behavior_not_implicitly_narrowed(tmp_path):
    root=tmp_path/'unscoped';root.mkdir()
    import subprocess
    subprocess.run(['git','init','-q',str(root)],check=True)
    put(root,ALLOWED,'def usable_entry():\n    return 17\n')
    put(root,DENIED,'def '+MARKER+'():\n    return 23\n')
    assert update(root)==0
    assert verify(root)['ok']
    g=Graph(root,root/DEFAULT_GRAPH)
    assert DENIED in json.dumps(rpc(g,'search',query=MARKER))



def test_real_stdio_direct_and_guarded_static(tmp_path):
    import os,sys,subprocess,socket,urllib.request,urllib.error,time
    root,public,denied,profiles=scenario(tmp_path)
    env=dict(os.environ)
    base=[sys.executable,'-B','-X','utf8','-m','projectmap']
    child=subprocess.Popen(base+['mcp','--root',str(root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                           text=True,encoding='utf8',env=env)
    def request(name,query,modern=False):
        params={'name':name,'arguments':{'query':query}}
        if modern:params['_meta']={'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{}}
        child.stdin.write(json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/call','params':params})+'\n');child.stdin.flush()
        return json.loads(child.stdout.readline())['result']
    try:
        assert DENIED in json.dumps(request('search',MARKER))
        manifest(root,'limited',profiles)
        assert request('search',MARKER,True)['isError']
        assert update(root)==0
        for modern in (False,True):
            value=json.dumps(request('search',MARKER,modern))
            assert DENIED not in value and MARKER not in value
            assert ALLOWED in json.dumps(request('search','usable_entry',modern))
    finally:
        child.stdin.close();child.wait(timeout=15)
        assert child.returncode==0,child.stderr.read()
    tool=Path(__file__).resolve().parents[1]/'map.py'
    result=subprocess.run([sys.executable,'-B','-X','utf8',str(tool),'call','--root',str(root),'task_context','--query','usable_entry','--profile','wide'],
                          capture_output=True,text=True,encoding='utf8',env=env,timeout=30)
    assert result.returncode!=0 and DENIED not in result.stdout+result.stderr and MARKER not in result.stdout+result.stderr
    result=subprocess.run([sys.executable,'-B','-X','utf8',str(tool),'call','--root',str(root),'task_context','--query','usable_entry','--profile','limited'],
                          capture_output=True,text=True,encoding='utf8',env=env,timeout=30)
    assert result.returncode==0 and ALLOWED in result.stdout,(result.returncode,result.stdout,result.stderr)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    serve=subprocess.Popen(base+['serve','--root',str(root),'--no-open','--port',str(port)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
    address='http://127.0.0.1:'+str(port)
    try:
        for _ in range(50):
            try:
                with urllib.request.urlopen(address+'/map.html',timeout=1) as response:
                    body=response.read();assert response.status==200
                break
            except OSError:
                if serve.poll() is not None:raise AssertionError(serve.communicate())
                time.sleep(.1)
        else:raise AssertionError('guarded server unavailable')
        assert DENIED.encode() not in body and MARKER.encode() not in body
        for route in ('/','/graph.json','/verified.json','/working/a/map.html'):
            with pytest.raises(urllib.error.HTTPError) as err:urllib.request.urlopen(address+route,timeout=2)
            assert err.value.code==404
        manifest(root,'wide',profiles)
        with pytest.raises(urllib.error.HTTPError) as err:urllib.request.urlopen(address+'/map.html',timeout=2)
        assert err.value.code==409
    finally:
        serve.terminate();serve.wait(timeout=15)



def test_active_authored_note_private_retention(tmp_path):
    from projectmap.row_annotations import LEDGER,load
    root,public,denied,profiles=scenario(tmp_path)
    manifest(root,'limited',profiles)
    assert update(root)==0
    md=root/'docs/PROJECT-MAP.md';lines=md.read_text('utf8').splitlines()
    prefix='| `'+ALLOWED+'` |'
    i=next(i for i,line in enumerate(lines) if line.startswith(prefix))
    note='Verified active authored design decision'
    lines[i]=lines[i].rsplit('|',2)[0]+'| '+note+' |'
    md.write_text('\n'.join(lines)+'\n',encoding='utf8')
    assert update(root)==0 and verify(root)['ok']
    notes=load(root/LEDGER)
    match=[r for r in notes if r['text']==note]
    assert len(match)==1 and match[0]['anchor']['paths']==[ALLOWED]
    assert note not in md.read_text('utf8')
    (root.parent/'authored-status.json').write_text(json.dumps({'status':'BLOCKED_PUBLIC_TEXT_SCOPE_PROOF_NOT_IMPLEMENTED',
        'private_retention':True,'identity':match[0]['id'],'status_in_ledger':match[0]['status'],'ledger_sha256':sha(root/LEDGER)},indent=2),encoding='utf8')
