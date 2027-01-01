import json
from types import SimpleNamespace
import pytest
from projectmap import check_import,check_runner,worklog,continuation_tools as ct,ts_links
from test_rc5_runner_repair_01 import prepared,TASK,CHECK

def test_uncommitted_receipt_does_not_count_as_previous_registered_result(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    original=check_import.atomic_evidence
    def fail_commit(path,body):
        if path.name=='evidence.json' and json.loads(body).get('checks',{}).get(CHECK,{}).get('status')=='FAIL':
            raise OSError('injected index commit failure')
        return original(path,body)
    with monkeypatch.context() as m:
        m.setattr(check_import,'atomic_evidence',fail_commit)
        m.setattr(check_runner,'capture',lambda *args:(1,b'fixture failure',False,None))
        with pytest.raises((ValueError,OSError)):
            check_runner.run(root,TASK,CHECK)
    home=worklog.folder(root,TASK)
    fail_receipts=[p.name for p in home.glob('bound-*.json') if json.loads(p.read_bytes())['status']=='FAIL']
    assert len(fail_receipts)==1
    assert worklog.completion(root,TASK)['statuses'][CHECK]=='NOT RUN'
    assert check_runner.run(root,TASK,CHECK)['recorded']=='PASS'
    result=check_runner.advice(root,TASK)['checks'][0]
    assert result['transition']=='PASS->PASS', 'A never committed FAIL is included as registered history'

def test_ts_empty_reference_rejected(tmp_path,monkeypatch):
    from projectmap.scip_wire import Index
    index=Index(); index.metadata.project_root=tmp_path.as_uri()
    texts={'a.ts':'function f() {}','b.ts':'g()'}
    for path in texts:
        (tmp_path/path).write_text(texts[path],encoding='utf8')
    for path,col,end,role in [('a.ts',9,10,1),('b.ts',0,0,0)]:
        doc=index.documents.add(relative_path=path,position_encoding=2,text=texts[path]);doc.occurrences.add(symbol='pkg/f',range=[0,col,end],symbol_roles=role)
    nodes={'file:'+p:dict(kind='file') for p in texts};nodes['id']=dict(kind='symbol',path='a.ts',line=1,label='f',id='id')
    graph=SimpleNamespace(root=tmp_path,nodes=nodes)
    monkeypatch.setattr(ts_links,'_checked',lambda g,p:(tmp_path/p).read_text('utf8'))
    try: result=ts_links.decode(graph,index)
    except ValueError: return
    assert not result['references'],'Zero-length occurrence became a reference'

def test_takeover_condition_nonempty():
    event=dict(kind='finish',ms=0,input_tokens=0,output_tokens=0,success=True)
    left=dict(task='fix',model='m',budget=100,known_files=['a'],checkpoint='rev',condition='',events=[event])
    right=dict(left,condition='map')
    with pytest.raises(ValueError):ct.pair(left,right)