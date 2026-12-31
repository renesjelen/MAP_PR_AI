"""Cross-layer annotation/task fingerprint regressions."""
import json
from pathlib import Path
import pytest
from projectmap.continuity import authored_map,inputs
from projectmap.config import load_config
from projectmap.freshness import update,verify,RECEIPT
from projectmap.row_annotations import LEDGER,load
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch

MD='docs/PROJECT-MAP.md'
A='left/orders.py'; B='right/orders.py'; MOVED='relocated/orders.py'
MARK='EQUAL_ANNOTATION_883'
def put(root,rel,text):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,'utf8');return p

def desc(root,path,text):
    p=root/MD;lines=p.read_text('utf8').splitlines()
    prefix='| '+chr(96)+path+chr(96)+' |'
    indices=[i for i,line in enumerate(lines) if line.startswith(prefix)]
    assert len(indices)==1
    i=indices[0];lines[i]=lines[i].rsplit('|',2)[0]+'| '+text+' |'
    p.write_text('\n'.join(lines)+'\n','utf8')

def fingerprint(root):
    cfg=load_config(root)
    return authored_map(root,cfg,inputs(root,cfg))

def call(root,name,save=False,**args):
    return json.loads(dispatch(name,Graph(root,root/'.projectmap/out/graph.json',lazy=True),args,save=save))

@pytest.fixture
def ready(tmp_path):
    p=tmp_path
    put(p,A,'def calculate(x): return x+1\n');put(p,B,'def calculate(x): return x-1\n')
    assert update(p)==0
    desc(p,A,MARK);desc(p,B,MARK)
    before=fingerprint(p)
    assert update(p)==0 and verify(p)['ok']
    assert fingerprint(p)==before
    rows=load(p/LEDGER)
    assert len(rows)==2 and len({r['id'] for r in rows})==2
    return p

def test_same_name_distinct_identity_move_and_restore(ready):
    p=ready;baseline=fingerprint(p)
    ids={r['key']:r['id'] for r in load(p/LEDGER)}
    target=p/MOVED;target.parent.mkdir();(p/A).rename(target)
    assert fingerprint(p)==baseline
    assert update(p)==0 and verify(p)['ok']
    assert fingerprint(p)==baseline
    rows={r['id']:r for r in load(p/LEDGER)}
    assert rows[ids[A]]['status']=='unresolved' and rows[ids[B]]['status']=='bound'
    target.rename(p/A)
    assert update(p)==0 and verify(p)['ok']
    assert fingerprint(p)==baseline
    assert {r['id'] for r in load(p/LEDGER)}==set(ids.values())

def test_clear_manual_edit_and_free_prose_stale_proof(ready):
    p=ready
    call(p,'task_prepare',True,task='NOTES',paths=[A,B])
    call(p,'change_review',True,task='NOTES')
    baseline=fingerprint(p)
    desc(p,B,MARK+'_edited')
    pending=fingerprint(p);assert pending!=baseline
    assert update(p)==0 and fingerprint(p)==pending
    assert 'different_sources' in call(p,'task_complete',task='NOTES')['blockers']
    call(p,'task_prepare',True,task='CLEAR',paths=[A,B])
    call(p,'change_review',True,task='CLEAR')
    desc(p,A,'')
    cleared=fingerprint(p);assert cleared!=pending
    assert update(p)==0 and fingerprint(p)==cleared
    assert 'different_sources' in call(p,'task_complete',task='CLEAR')['blockers']
    assert any(r['key']==A and r['status']=='retired' for r in load(p/LEDGER))
    call(p,'task_prepare',True,task='PROSE',paths=[A,B])
    call(p,'change_review',True,task='PROSE')
    md=p/MD;md.write_text(md.read_text('utf8')+'\nAuthor note.\n','utf8')
    assert fingerprint(p)!=cleared
    assert update(p)==0
    assert 'different_sources' in call(p,'task_complete',task='PROSE')['blockers']

def test_ledger_receipt_is_not_bypassed(ready):
    p=ready;baseline=fingerprint(p)
    call(p,'task_prepare',True,task='SEALED',paths=[A])
    call(p,'change_review',True,task='SEALED')
    receipt=p/RECEIPT;value=json.loads(receipt.read_text('utf8'))
    value['artifacts'][LEDGER]='0'*64
    receipt.write_text(json.dumps(value),'utf8')
    assert fingerprint(p)!=baseline
    status=call(p,'task_complete',task='SEALED')
    assert 'map_not_verified' in status['blockers'] and 'different_sources' in status['blockers']
    assert not status['evidence_recorded']

def test_scope_private_ledger_not_in_public_fingerprint_or_response(ready):
    p=ready
    desc(p,A,'PRIVATE_FINGERPRINT_884')
    assert update(p)==0
    put(p,'.projectmap/config.yaml','ignore:\n  - left/orders.py\n')
    assert update(p)==0 and verify(p)['ok']
    assert any(r['text']=='PRIVATE_FINGERPRINT_884' for r in load(p/LEDGER))
    assert 'PRIVATE_FINGERPRINT_884' not in json.dumps(fingerprint(p))
    visible=call(p,'project_knowledge',mode='annotations')
    assert 'PRIVATE_FINGERPRINT_884' not in json.dumps(visible) and A not in json.dumps(visible)
