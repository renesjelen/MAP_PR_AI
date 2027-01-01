"""Pinned legacy adoption is explicit and fail-closed; hidden notes stay private."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import pytest
from projectmap.freshness import update,verify,sha,RECEIPT,PRIMARY_PENDING
from projectmap.context import tracked_files
from projectmap.config import load_config
from projectmap.row_annotations import ADOPTION,LEDGER,load,digest,prepare_legacy_adoption
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch

TOOL=Path(__file__).resolve().parents[1]
MD='docs/PROJECT-MAP.md';GRAPH='.projectmap/out/graph.json'
SOURCE='src/service.py'
NOTE='LEGACY_AUTHORED_NOTE_735'
SECRET='PRIVATE_LEGACY_NOTE_736'
def put(root,rel,text):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,'utf8');return p

def legacy(root,private=False):
    put(root,SOURCE,'def calculate(x): return x+1\n')
    body='# Legacy\n\n<!-- projectmap:begin modules -->\n| File | Definitions | Note |\n|---|---|---|\n'
    body+='| '+chr(96)+SOURCE+chr(96)+' | calculate | '+NOTE+' |\n'
    if private:
        path='.projectmap/private-sessions/private.py'
        put(root,path,'def hidden(): return 1\n')
        body+='| '+chr(96)+path+chr(96)+' | hidden | '+SECRET+' |\n'
    put(root,MD,body+'<!-- projectmap:end -->\n')
    return root

def ask(root):
    return json.loads(dispatch('project_knowledge',Graph(root,root/GRAPH,lazy=True),{'mode':'annotations'}))

def test_unpinned_ordinary_legacy_fails_closed(tmp_path):
    p=legacy(tmp_path)
    assert update(p)==0
    row,=load(p/LEDGER)
    assert row['text']==NOTE and row['status']=='unresolved' and not row['anchor']['proven']
    assert row['provenance']=='unverified' and not verify(p,complete=True)['ok']

def test_prepare_actual_cli_and_verify_pinned_adoption(tmp_path):
    p=legacy(tmp_path)
    cmd=[sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'adopt-legacy','--root',str(p),'--no-models']
    result=subprocess.run(cmd,capture_output=True,text=True,encoding='utf8',timeout=40)
    assert result.returncode==0,result.stderr
    prepared=json.loads(result.stdout)
    assert prepared['rows']==1 and not prepared['published']
    assert not (p/GRAPH).exists() and not (p/LEDGER).exists() and not (p/RECEIPT).exists()
    assert ADOPTION not in tracked_files(p,config=load_config(p))
    assert update(p)==0 and verify(p)['ok']
    row,=load(p/LEDGER)
    assert row['status']=='bound' and row['provenance']=='pinned_legacy_adoption' and row['text']==NOTE
    assert row['anchor']['hashes'][SOURCE]==sha(p/SOURCE)
    assert ask(p)['items'][0]['provenance']=='pinned_legacy_adoption'
    assert update(p)==0 and len(load(p/LEDGER))==1

@pytest.mark.parametrize('tamper',['source','markdown','anchor','scope'])
def test_forged_or_stale_declaration_never_publishes(tmp_path,tamper):
    p=legacy(tmp_path)
    prepare_legacy_adoption(p)
    manifest=p/ADOPTION
    if tamper=='source':
        put(p,SOURCE,'def calculate(x): return x+77\n')
    elif tamper=='markdown':
        put(p,MD,(p/MD).read_text('utf8').replace(NOTE,NOTE+'_changed'))
    else:
        obj=json.loads(manifest.read_text('utf8'))
        if tamper=='anchor':
            obj['rows'][0]['anchor']['identity']='0'*64
        else:
            obj['scope_sha256']='1'*64
            obj['rows'][0]['anchor']['paths']=['.projectmap/private-sessions/'+SECRET+'.py']
        obj['checksum']=digest({k:v for k,v in obj.items() if k!='checksum'})
        manifest.write_text(json.dumps(obj),'utf8')
    before=sha(p/MD)
    with pytest.raises(ValueError,match='does not match') as err:
        update(p)
    assert SECRET not in str(err.value)
    assert sha(p/MD)==before
    assert not any((p/f).exists() for f in (GRAPH,LEDGER,RECEIPT,PRIMARY_PENDING))
    assert not verify(p)['ok']

def test_private_legacy_note_never_enters_adoption_or_public_view(tmp_path):
    p=legacy(tmp_path,private=True)
    with pytest.raises(ValueError) as err:
        prepare_legacy_adoption(p)
    assert SECRET not in str(err.value)
    assert not (p/ADOPTION).exists()
    assert update(p)==0
    assert any(r['text']==SECRET and not r['anchor']['proven'] for r in load(p/LEDGER))
    for f in (MD,GRAPH,'.projectmap/out/map.html','.projectmap/out/knowledge-atlas.md'):
        assert SECRET not in (p/f).read_text('utf8')
    assert SECRET not in json.dumps(ask(p))

def test_saved_manifest_never_rebinds_after_prior_damage(tmp_path):
    p=legacy(tmp_path)
    prepare_legacy_adoption(p);assert update(p)==0
    row,=load(p/LEDGER);aid=row['id']
    (p/GRAPH).unlink()
    put(p,SOURCE,'def calculate(x): return "another entity"\n')
    assert update(p)==0
    row,=load(p/LEDGER)
    assert row['id']==aid and row['status']=='unresolved'
    assert row['provenance']=='pinned_legacy_adoption'

def test_local_completion_does_not_export_inactive_notes(tmp_path):
    p=shutil.copytree(TOOL/'examples/versioned',tmp_path/'versioned')
    assert update(p)==0
    status=verify(p,complete=True)
    assert status['ok'] and status['unfinished']==0 and status['public_unfinished']==0
    rows=load(p/LEDGER)
    hidden=next(r for r in rows if r['section']=='modules' and r['key']=='old/page.js')
    assert hidden['status']=='unresolved' and hidden['provenance']=='unverified' and not hidden['anchor']['proven']
    for f in (MD,GRAPH,'.projectmap/out/map.html','.projectmap/out/knowledge-atlas.md'):
        assert hidden['text'] not in (p/f).read_text('utf8')
    assert hidden['text'] not in json.dumps(ask(p),ensure_ascii=False)

def test_profile_rejection_preserves_committed_outputs(tmp_path):
    p=shutil.copytree(TOOL/'examples/versioned',tmp_path/'versioned')
    assert update(p)==0
    files=(MD,GRAPH,LEDGER,RECEIPT,'.projectmap/out/map.html','.projectmap/out/knowledge-atlas.md')
    before={f:sha(p/f) for f in files}
    source=p/'src/api.py';original=source.read_bytes()
    source.write_bytes(original+b'\n# drift\n')
    assert update(p)!=0
    assert {f:sha(p/f) for f in files}==before and not (p/PRIMARY_PENDING).exists()
    assert not verify(p)['ok']
    source.write_bytes(original)
    model=p/'.projectmap/release.json';value=json.loads(model.read_text('utf8'))
    value['profiles']['current']['journeys']['C01']['steps']=['old/page.js::openList']
    model.write_text(json.dumps(value),'utf8')
    assert update(p)!=0
    # A changed invalid authority cannot keep the prior public generation
    # active; preserve its exact bytes in private quarantine instead.
    from projectmap.primary_update import QUARANTINE
    public=[f for f in files if f!=LEDGER]
    assert all(not (p/f).exists() for f in public)
    saved={sha(f) for f in (p/QUARANTINE).rglob('*.bin')}
    assert {before[f] for f in public}<=saved
    assert sha(p/LEDGER)==before[LEDGER] and not (p/PRIMARY_PENDING).exists()
    assert not verify(p)['ok']
