"""Independent-review failures: legacy adoption scope, provenance and public aggregates."""
import json
from pathlib import Path
import subprocess
import sys
import pytest
from projectmap.freshness import update,verify,sha,RECEIPT,HTML,ATLAS
from projectmap.row_annotations import ADOPTION,LEDGER,load,prepare_legacy_adoption
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch

TOOL=Path(__file__).resolve().parents[1]
MD='docs/PROJECT-MAP.md';GRAPH='.projectmap/out/graph.json'
LEFT='src/left.py';RIGHT='src/right_sensitive_901.py'
LEFT_NOTE='PUBLIC_NOTE_901';RIGHT_NOTE='INACTIVE_PRIVATE_NOTE_901'
def put(root,rel,text):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,'utf8');return p

def legacy(root,*,profile=False,hidden_note=True):
    put(root,LEFT,'def calculate(x): return x+1\n')
    put(root,RIGHT,'def calculate(x): return x-1\n')
    body='# Legacy\n\n<!-- projectmap:begin modules -->\n| File | Definitions | Note |\n|---|---|---|\n'
    body+='| '+chr(96)+LEFT+chr(96)+' | calculate | '+LEFT_NOTE+' |\n'
    body+='| '+chr(96)+RIGHT+chr(96)+' | calculate | '+(RIGHT_NOTE if hidden_note else '')+' |\n'
    put(root,MD,body+'<!-- projectmap:end -->\n')
    if profile:
        # Metadata is still authoritative even when the file is deliberately
        # excluded from graph nodes, so file-list-only proof is insufficient.
        put(root,'.projectmap/config.yaml','ignore: [".projectmap/release.json"]\n')
        model=dict(schema=1,active='left',profiles={
            'left':dict(version='1',pins={LEFT:sha(root/LEFT)}),
            'right':dict(version='1',pins={RIGHT:sha(root/RIGHT)})})
        put(root,'.projectmap/release.json',json.dumps(model))
    return root

def pinned_active_notes(root):
    # Scoped free prose is private. Only explicit pinned source excerpts
    # appear in the public map; include proof for the complete active example.
    notes='docs/active-notes.md';claims='docs/active-proofs.json'
    values=[('modules',LEFT,LEFT_NOTE),('subsystems','src','Active source subsystem'),
            ('subsystems','docs','Pinned annotation input subsystem')]
    put(root,notes,'\n'.join(v[2] for v in values)+'\n')
    import hashlib
    records=[dict(section=section,key=key,source=notes,line=i+1,text_sha256=hashlib.sha256(text.encode()).hexdigest())
             for i,(section,key,text) in enumerate(values)]
    put(root,claims,json.dumps(dict(schema=1,records=records)))
    path=root/'.projectmap/release.json';model=json.loads(path.read_text('utf8'))
    active=model['profiles']['left'];active['pins'].update({x:sha(root/x) for x in (notes,claims)})
    active['annotation_sources']=[claims];put(root,'.projectmap/release.json',json.dumps(model))
    return root


def test_inactive_legacy_note_cannot_be_adopted_as_current(tmp_path):
    p=legacy(tmp_path,profile=True)
    with pytest.raises(ValueError,match='scope is not proved'):
        prepare_legacy_adoption(p)
    assert not (p/ADOPTION).exists()
    assert update(p)==0
    assert RIGHT_NOTE in json.dumps(load(p/LEDGER))
    assert RIGHT_NOTE not in (p/GRAPH).read_text('utf8')


def actual_mcp(root,requests):
    packets=[dict(id=i+1,jsonrpc='2.0',method='tools/call',params=dict(name=name,arguments=args))
             for i,(name,args) in enumerate(requests)]
    p=subprocess.run([sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'mcp','--root',str(root),'--no-models'],
                     input='\n'.join(json.dumps(x) for x in packets)+'\n',capture_output=True,text=True,encoding='utf8',timeout=40)
    assert p.returncode==0,p.stderr
    return [json.loads(line)['result'] for line in p.stdout.splitlines() if line.strip()]

def test_active_profile_switch_even_if_release_ignored_invalidates_declaration(tmp_path):
    p=legacy(tmp_path,profile=True,hidden_note=False)
    prepare_legacy_adoption(p)
    model=p/'.projectmap/release.json'
    obj=json.loads(model.read_text('utf8'));obj['active']='right';model.write_text(json.dumps(obj),'utf8')
    with pytest.raises(ValueError,match='adoption'):
        update(p)
    assert not (p/GRAPH).exists() and not (p/LEDGER).exists() and not (p/RECEIPT).exists()

@pytest.mark.parametrize('operation',['delete','tamper'])
def test_consumed_proof_survives_original_declaration_change(tmp_path,operation):
    p=legacy(tmp_path)
    prepare_legacy_adoption(p)
    raw=(p/ADOPTION).read_bytes();original=json.loads(raw)
    import hashlib
    original_sha=hashlib.sha256(raw).hexdigest()
    assert update(p)==0
    if operation=='delete':(p/ADOPTION).unlink()
    else:put(p,ADOPTION,'{"forged": true}')
    assert update(p)==0 and verify(p)['ok']
    for row in load(p/LEDGER):
        assert row['provenance']=='pinned_legacy_adoption'
        proof=row.get('adoption_proof')
        assert proof and proof['manifest_sha256']==original_sha
        assert proof['checksum']==original['checksum'] and proof['map_sha256']==original['map_sha256'] and proof['scope_sha256']==original['scope_sha256']
    public=json.loads(dispatch('project_knowledge',Graph(p,p/GRAPH,lazy=True),{'mode':'annotations'}))
    assert all('adoption_proof' not in row for row in public['items'])

@pytest.mark.parametrize('artifact',[HTML,ATLAS])
def test_partial_primary_artifact_blocks_virgin_preparation(tmp_path,artifact):
    p=legacy(tmp_path)
    put(p,artifact,'old partial artifact')
    with pytest.raises(ValueError,match='virgin'):
        prepare_legacy_adoption(p)
    assert not (p/ADOPTION).exists()

def test_partial_primary_artifact_blocks_consumption(tmp_path):
    p=legacy(tmp_path)
    prepare_legacy_adoption(p)
    put(p,HTML,'old partial artifact')
    with pytest.raises(ValueError,match='virgin'):
        update(p)
    assert (p/HTML).read_text('utf8')=='old partial artifact' and not (p/LEDGER).exists()

def test_public_mcp_coverage_cannot_infer_inactive_note(tmp_path):
    both=legacy(tmp_path/'both',profile=True)
    left=legacy(tmp_path/'left',profile=True,hidden_note=False)
    for p in (both,left):
        pinned_active_notes(p);assert update(p)==0
    assert (both/MD).read_text('utf8')==(left/MD).read_text('utf8')
    assert load(both/LEDGER)!=load(left/LEDGER)
    assert verify(both)['unfinished']==verify(left)['unfinished'] # active-only totals
    req=[('verify_map',{}),('quality',{'profile':'left'}),('project_knowledge',{'mode':'annotations'})]
    a=actual_mcp(both,req);b=actual_mcp(left,req)
    assert all(not x['isError'] for x in a+b)
    aa=[json.loads(x['content'][0]['text']) for x in a];bb=[json.loads(x['content'][0]['text']) for x in b]
    assert aa[2]['items']==bb[2]['items'] and RIGHT_NOTE not in json.dumps(aa)
    assert aa[0]['unfinished']==bb[0]['unfinished'],(aa[0],bb[0])
    assert aa[1]['unfinished']==bb[1]['unfinished'],(aa[1],bb[1])
    assert aa[0]['unfinished']==0 and aa[1]['unfinished']==0
    assert aa[0]['verification_scope']=='active-profile-public'

def test_public_verify_does_not_echo_inactive_source_delta(tmp_path):
    p=legacy(tmp_path,profile=True)
    pinned_active_notes(p);assert update(p)==0
    put(p,RIGHT,'def calculate(x): return 901\n')
    results=actual_mcp(p,[('verify_map',{}),('quality',{'profile':'left'})])
    for result in results:
        assert RIGHT not in json.dumps(result),result


def test_old_schema_three_adoption_without_original_proof_not_resealed(tmp_path):
    p=legacy(tmp_path)
    prepare_legacy_adoption(p);assert update(p)==0
    ledger=p/LEDGER;value=json.loads(ledger.read_text('utf8'))
    assert value['schema']==4
    value['schema']=3
    for row in value['records']:row.pop('adoption_proof')
    from projectmap.row_annotations import digest
    value['checksum']=digest({k:v for k,v in value.items() if k!='checksum'})
    ledger.write_text(json.dumps(value),'utf8')
    before=ledger.read_bytes()
    with pytest.raises(ValueError,match='original adoption proof'):
        update(p)
    assert ledger.read_bytes()==before and not verify(p)['ok']
