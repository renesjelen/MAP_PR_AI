"""Combined active authority + actual normalized coverage lifecycle, no source execution."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
import pytest
from projectmap import coverage_ledger as ledger
from projectmap.cli import main
from projectmap.mcp_server import Graph,handle
from projectmap.freshness import HTML,ATLAS,RECEIPT
from projectmap.primary_update import PRIMARY_STORE
from test_coverage_ledger import initialize,write,git


def test_scoped_actual_coverage_lifecycle(tmp_path,capsys):
    external=os.getenv('PROJECTMAP_ACTUAL_COVERAGE_DIRECTORY')
    if not external: pytest.skip('explicit pinned actual input not provided')
    external=Path(external); f=external/'normalized-actual/imported.json'; m=external/'normalized-actual/normalized-manifest.json'
    data=json.loads(f.read_bytes()); h=hashlib.sha256(f.read_bytes()).hexdigest()
    assert h=='439e9cdf7b96cabb71a6c869cb52832a47a05c29bd327544f6f591a761375f85'
    pins=json.loads(m.read_bytes())['source_files']; root=tmp_path/'work'; initialize(root)
    for path,pin in pins.items():
        raw=(external/'source-copy'/path).read_bytes(); assert ledger.sha(raw)==pin; write(root,path,raw)
    git(root,'add','-f','--',*pins,'.gitignore'); git(root,'commit','-m','captured source copy')
    exact=[row for row in data['observations'] if row['attribution']=='EXACT']; assert len(exact)==17
    denied=ledger.node_path(exact[0]['nodeid']); target=exact[0]['source_path']; assert denied!=target
    model={'schema':1,'active':'wide','profiles':{'wide':{'version':'one','pins':pins},'limited':{'version':'two','pins':{k:v for k,v in pins.items() if k!=denied}}}}
    write(root,'.projectmap/release.json',ledger.packed(model)); assert main(['map','--root',str(root)])==0; capsys.readouterr()
    graph=root/'.projectmap/out/graph.json'; g=Graph(root,graph)
    def outputs(): return [graph,root/HTML,root/ATLAS,root/'docs/PROJECT-MAP.md',root/RECEIPT,*sorted((root/PRIMARY_STORE).glob('*.json'))]
    def hashes(): return {str(p):ledger.sha(p.read_bytes()) for p in outputs() if p.is_file()}
    before=hashes(); empty=json.loads(g.guarded(lambda g,_:ledger.render_projection(g),{})); assert empty['status']=='UNKNOWN'
    assert main(['coverage-import','--root',str(root),'--artifact',str(f),'--sha256',h,'--manifest',str(m)])==0; assert json.loads(capsys.readouterr().out)['status']=='IMPORTED'
    observed=json.loads(g.guarded(lambda g,_:ledger.render_projection(g),{})); assert len(observed['runtime_observations'])==len(data['observations']) and all(r['source_relation']=='CURRENT' for r in observed['runtime_observations']); assert hashes()==before
    key=lambda row:(row['source_path'],row['line'],row['nodeid'],row['phase']); assert sorted(map(str,map(key,observed['runtime_observations'])))==sorted(map(str,map(key,data['observations'])))
    record=next((root/ledger.LEDGER).glob('*.json')); record_hash=ledger.sha(record.read_bytes())
    def rpc(g,flag,profile=None):
        args={'query':target,'runtime_evidence':flag}
        if profile: args['profile']=profile
        return handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'impact','arguments':args}},g)['result']
    for flag in (False,True): assert denied in json.dumps(rpc(g,flag))
    model['active']='limited'; write(root,'.projectmap/release.json',ledger.packed(model))
    for flag in (False,True):
        reply=rpc(g,flag); assert reply['isError'] and denied not in json.dumps(reply)
    assert main(['map','--root',str(root)])==0; capsys.readouterr()
    for p in outputs():
        if p.is_file(): assert denied.encode() not in p.read_bytes(),str(p)
    for graph_instance in (g,Graph(root,graph)):
        for flag in (False,True):
            reply=rpc(graph_instance,flag); assert not reply['isError'] and denied not in json.dumps(reply) and target in json.dumps(reply)
    projection=json.loads(g.guarded(lambda g,_:ledger.render_projection(g),{})); assert denied not in json.dumps(projection)
    assert all(row['source_relation']=='HISTORIC' and row['current_test_outcome']=='UNKNOWN' for row in projection['runtime_observations']); assert all(row['current_outcome']=='UNKNOWN' for row in projection['test_results'])
    assert ledger.sha(record.read_bytes())==record_hash and ledger.sha(f.read_bytes())==h
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONUTF8':'1'}
    for flag in (False,True):
        result=subprocess.run([sys.executable,'-B','-m','projectmap.launcher','call','impact','--root',str(root),'--query',target,'--args',json.dumps({'runtime_evidence':flag}),'--no-models'],capture_output=True,env=env)
        assert result.returncode==0 and denied.encode() not in result.stdout+result.stderr and target.encode() in result.stdout
