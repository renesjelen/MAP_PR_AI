"""Stage1 predeclared generic controls; no real user content/model."""
import hashlib,json
from pathlib import Path
import pytest
from projectmap.freshness import update,verify,sha,HTML,ATLAS,RECEIPT
from projectmap.config import DEFAULT_GRAPH
from projectmap.mcp_server import Graph,handle
from projectmap.row_annotations import LEDGER,load as load_notes
from projectmap.scope_records import STORE,load as load_proofs,encode

TARGET='app/service.py';SECRET='internal/closed.py'
SOURCE='docs/active-note.md';HIDDEN_SOURCE='docs/inactive-note.md'
DECL='docs/annotation-proof.json';HIDDEN_DECL='docs/inactive-proof.json'
PUBLIC='Source proven active design note Q783'
PRIVATE='Denied design note Q784'
MANUAL='Unverified original manual prose Q785'


def put(root,path,text):
    p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf8');return p


def text_sha(text):return hashlib.sha256(text.encode('utf8')).hexdigest()


def claim(target,source,text):
    return {'section':'modules','key':target,'source':source,'line':1,'text_sha256':text_sha(text)}


def declaration(root,path,claims):put(root,path,json.dumps({'schema':1,'records':claims}))


def profiles(root):
    full={p:sha(root/p) for p in (TARGET,SECRET,SOURCE,HIDDEN_SOURCE,DECL,HIDDEN_DECL)}
    active={p:full[p] for p in (TARGET,SOURCE,DECL)}
    return {'wide':{'version':'one','pins':full,'annotation_sources':[DECL,HIDDEN_DECL]},
            'limited':{'version':'two','pins':active,'annotation_sources':[DECL]}}


def manifest(root,active,p):put(root,'.projectmap/release.json',json.dumps({'schema':1,'active':active,'profiles':p}))


def fixture(tmp_path):
    root=tmp_path/'workspace';root.mkdir()
    put(root,TARGET,'def active_target():\n    return 17\n')
    put(root,SECRET,'def closed_target():\n    return 23\n')
    put(root,SOURCE,PUBLIC+'\n');put(root,HIDDEN_SOURCE,PRIVATE+'\n')
    declaration(root,DECL,[claim(TARGET,SOURCE,PUBLIC)])
    declaration(root,HIDDEN_DECL,[claim(SECRET,HIDDEN_SOURCE,PRIVATE)])
    return root


def rows(root):return json.loads((root/DEFAULT_GRAPH).read_text('utf8'))['row_annotations']


def public_artifacts(root):return [root/DEFAULT_GRAPH,root/'docs/PROJECT-MAP.md',root/HTML,root/ATLAS]


def rpc(g,name,**arguments):
    return handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':arguments}},g)['result']


def assert_proof(root,expected):
    r=next(r for r in rows(root) if r['text']==expected)
    proof=r['scope_source_proof'];assert proof['text_sha256']==text_sha(expected)
    assert proof['source_sha256']==sha(root/proof['source'])
    for p in public_artifacts(root):assert expected in p.read_text('utf8'),p
    assert verify(root)['ok']
    assert json.loads((root/RECEIPT).read_text('utf8'))['artifacts'][STORE]==sha(root/STORE)
    return r['id']


def test_autonomous_exact_source_excerpt_narrow_and_restore(tmp_path,monkeypatch):
    root=fixture(tmp_path);all_profiles=profiles(root)
    manifest(root,'wide',all_profiles);assert update(root)==0
    positive_id=assert_proof(root,PUBLIC);hidden_id=assert_proof(root,PRIVATE)
    g=Graph(root,root/DEFAULT_GRAPH)
    manifest(root,'limited',all_profiles)
    assert rpc(g,'search',query='closed_target')['isError']
    base=Path.open;denied={root/SECRET,root/HIDDEN_SOURCE,root/HIDDEN_DECL};opened=[]
    def monitor(self,*a,**kw):
        if self in denied:opened.append(str(self));raise AssertionError('Denied exact input was opened')
        return base(self,*a,**kw)
    monkeypatch.setattr(Path,'open',monitor)
    assert update(root)==0
    assert assert_proof(root,PUBLIC)==positive_id
    for p in public_artifacts(root):
        text=p.read_text('utf8');assert PRIVATE not in text and SECRET not in text and HIDDEN_SOURCE not in text and HIDDEN_DECL not in text
    assert PRIVATE in json.dumps(load_proofs(root/STORE)) # private history retained
    assert not opened
    monkeypatch.setattr(Path,'open',base)
    manifest(root,'wide',all_profiles);assert update(root)==0
    assert assert_proof(root,PUBLIC)==positive_id
    assert assert_proof(root,PRIVATE)==hidden_id


def test_manual_draft_preserved_not_promoted(tmp_path):
    root=fixture(tmp_path);manifest(root,'limited',profiles(root));assert update(root)==0
    ident=assert_proof(root,PUBLIC)
    md=root/'docs/PROJECT-MAP.md';lines=md.read_text('utf8').splitlines()
    i=next(i for i,line in enumerate(lines) if line.startswith('| `'+TARGET+'` |'))
    lines[i]=lines[i].rsplit('|',2)[0]+'| '+MANUAL+' |';md.write_text('\n'.join(lines)+'\n',encoding='utf8')
    assert update(root)==0
    assert assert_proof(root,PUBLIC)==ident
    assert any(r['text']==MANUAL for r in load_notes(root/LEDGER))
    assert any(r['id']==ident and r['text']==PUBLIC for r in load_proofs(root/STORE))
    for p in public_artifacts(root):assert MANUAL not in p.read_text('utf8')


def test_bad_excerpt_and_denied_reference_reject_without_open(tmp_path,monkeypatch):
    root=fixture(tmp_path);manifest(root,'wide',profiles(root));assert update(root)==0
    g=Graph(root,root/DEFAULT_GRAPH)
    declaration(root,DECL,[claim(TARGET,HIDDEN_SOURCE,PRIVATE)])
    manifest(root,'limited',profiles(root))
    denied=root/HIDDEN_SOURCE;opened=[];base=Path.open
    def monitor(self,*a,**kw):
        if self==denied:opened.append(str(self));raise AssertionError('Inactive source opened')
        return base(self,*a,**kw)
    monkeypatch.setattr(Path,'open',monitor)
    with pytest.raises(ValueError,match='Scoped annotation proof invalid or stale'):update(root)
    assert rpc(g,'search',query='closed_target')['isError']
    assert not opened
    for p in public_artifacts(root):assert not p.exists() or PRIVATE not in p.read_text('utf8')


def test_exact_receipt_blocks_tampered_proof_history(tmp_path):
    root=fixture(tmp_path);manifest(root,'limited',profiles(root));assert update(root)==0
    saved=load_proofs(root/STORE);assert saved
    (root/STORE).write_text(encode([]),encoding='utf8') # valid checksum but wrong prior receipt
    assert not verify(root)['ok']
    with pytest.raises(ValueError,match='Historical scope annotation ledger is unverified'):update(root)
    assert load_proofs(root/STORE)==[] # fail closed; never silently rewrite


def test_scope_proof_journal_rollback_does_not_restore_wide(tmp_path,monkeypatch):
    from projectmap.primary_update import Publication
    root=fixture(tmp_path);all_profiles=profiles(root);manifest(root,'wide',all_profiles);assert update(root)==0
    old=sha(root/STORE);g=Graph(root,root/DEFAULT_GRAPH)
    manifest(root,'limited',all_profiles)
    orig=Publication.write
    def fault(self,path,text):
        orig(self,path,text)
        if path==root/STORE:raise ValueError('injected scope proof write fault')
    monkeypatch.setattr(Publication,'write',fault)
    with pytest.raises(ValueError,match='injected'):update(root)
    assert rpc(g,'search',query='closed_target')['isError']
    assert sha(root/STORE)==old
    for p in public_artifacts(root):assert not p.exists() or PRIVATE not in p.read_text('utf8')
    monkeypatch.setattr(Publication,'write',orig)
    assert update(root)==0 and assert_proof(root,PUBLIC)


def test_portable_annotation_view_legacy_and_modern(tmp_path):
    import os,sys,subprocess
    root=fixture(tmp_path);all_profiles=profiles(root);manifest(root,'limited',all_profiles);assert update(root)==0
    tool=Path(__file__).resolve().parents[1]/'map.py';base=[sys.executable,'-B','-X','utf8',str(tool)]
    direct=subprocess.run(base+['call','--root',str(root),'project_knowledge','--mode','annotations'],
        capture_output=True,text=True,encoding='utf8',env=os.environ.copy(),timeout=30)
    assert direct.returncode==0,(direct.stdout,direct.stderr)
    assert PUBLIC in direct.stdout and PRIVATE not in direct.stdout and SECRET not in direct.stdout
    requests=[]
    for i,modern in enumerate((False,True)):
        params={'name':'project_knowledge','arguments':{'mode':'annotations'}}
        if modern:params['_meta']={'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{}}
        requests.append(json.dumps({'jsonrpc':'2.0','id':i,'method':'tools/call','params':params}))
    res=subprocess.run(base+['mcp','--root',str(root)],input='\n'.join(requests)+'\n',capture_output=True,text=True,encoding='utf8',env=os.environ.copy(),timeout=30)
    assert res.returncode==0,(res.stdout,res.stderr)
    replies=[json.loads(line)['result'] for line in res.stdout.splitlines()]
    assert len(replies)==2 and all(r['isError'] is False for r in replies)
    assert all(PUBLIC in json.dumps(r) and PRIVATE not in json.dumps(r) and SECRET not in json.dumps(r) for r in replies)
