import json
from functools import partial
from pathlib import Path

import pytest

from projectmap import descriptions, enrichment, neighbors, perspectives
from projectmap.config import CONFIG_PATH
from projectmap.freshness import update, verify, RECEIPT, sha
from projectmap.task_tools import digest

MODEL='local-test'
SENTENCE='\u041e\u0431\u0440\u0430\u0431\u0430\u0442\u044b\u0432\u0430\u0435\u0442 \u0434\u0430\u043d\u043d\u044b\u0435.'
PAIR=SENTENCE+' | \u0412\u043e\u0437\u0432\u0440\u0430\u0449\u0430\u0435\u0442 \u0440\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442.'
GRAPH='.projectmap/out/graph.json'


def model_info(route, size=1):
    assert route=='api/v1/models'
    return {'models':[{'size_bytes':size,'loaded_instances':[{'id':MODEL}]}]}


def put(root,rel,text):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(text,'utf8')
    return p


def make_graph(root):
    body='def a():\n    return b()\n\ndef b():\n    return 3\n'
    put(root,'app.py',body)
    put(root,CONFIG_PATH,'descriptions:\n  model: local-test\n  paths: [auto]\n  perspectives: true\n  neighbors: true\n')
    return body


def cached(root,g,paths,**opts):
    return descriptions.generate(g,MODEL,paths,request=model_info,infer=lambda model,prompt:SENTENCE,**opts)


def legacy(root):
    from projectmap.build import build_graph
    from projectmap.config import load_config
    make_graph(root)
    graph=build_graph(root,load_config(root),history_limit=0)
    graph['source'].pop('version',None)
    graph['source'].pop('metadata',None)
    put(root,GRAPH,json.dumps(graph))
    return enrichment.snapshot(root)[1]


def test_inventory_read_only_and_legacy_refusal(tmp_path):
    p=tmp_path/'repo';p.mkdir();(p/'.git').mkdir()
    g=legacy(p)
    before=sha(p/GRAPH)
    assert enrichment.status(p)['state']=='partial'
    assert enrichment.status(p)['layers']['descriptions']['stored']==0
    assert enrichment.status(p,exact=True)['layers']['descriptions']['verified']==0
    with pytest.raises(ValueError,match='Legacy graph'):
        enrichment.resume(p)
    assert not (p/RECEIPT).exists()
    assert sha(p/GRAPH)==before
    assert not (p/'.projectmap/out/descriptions.json').exists()
    other=tmp_path/'empty';other.mkdir();(other/'.git').mkdir()
    result=enrichment.workspace(tmp_path)
    assert {r['project']:r['graph'] for r in result['projects']}=={'repo':'legacy','empty':'missing'}


def test_failure_mid_batch_retains_success_and_reuses(tmp_path):
    g=legacy(tmp_path);nodes=enrichment.eligible(g,enrichment.snapshot(tmp_path)[0])
    assert len(nodes)==2
    first=nodes[0]['label']
    def infer(model,prompt):
        if json.loads(prompt)['function']!=first:raise TimeoutError('synthetic stop')
        return SENTENCE
    with pytest.raises(TimeoutError):
        descriptions.generate(g,MODEL,['app.py'],request=model_info,infer=infer)
    part=enrichment.status(tmp_path,exact=True)
    assert part['layers']['descriptions']['verified']==1
    assert part['layers']['neighbors']['state']=='blocked_by_descriptions'
    cache=tmp_path/'.projectmap/out/descriptions.json';before=sha(cache)
    with pytest.raises(ValueError,match='another model revision'):
        descriptions.generate(g,MODEL,['app.py'],request=lambda route:model_info(route,2),
                              infer=lambda *_:pytest.fail('must not regenerate'),preserve_revision=True)
    assert sha(cache)==before
    assert cached(tmp_path,g,['app.py'])==(2,2,1)
    assert cached(tmp_path,g,['app.py'])==(2,2,0)


def test_resume_verified_graph_preserves_primary_receipt(tmp_path,monkeypatch):
    make_graph(tmp_path)
    monkeypatch.setenv('PROJECTMAP_NO_MODELS','1')
    assert update(tmp_path)==0
    assert verify(tmp_path)['ok']
    files=[tmp_path/p for p in (GRAPH,RECEIPT,'docs/PROJECT-MAP.md','.projectmap/out/map.html')]
    before={p:sha(p) for p in files}
    real=descriptions.generate
    def base(g,model,paths,**opts):
        return real(g,model,paths,request=model_info,infer=lambda *_:SENTENCE,**opts)
    def pair(g,model,paths,**opts):
        return real(g,model,paths,request=model_info,infer=lambda *_:PAIR,filename=perspectives.CACHE,
                    entries=perspectives.entries,validator=perspectives.pair_ok,**opts)
    def contextual(g,model,paths,**opts):
        return real(g,model,paths,request=model_info,infer=lambda *_:SENTENCE,filename=neighbors.CACHE,
                    entries=partial(neighbors.entries,model=model),**opts)
    monkeypatch.setattr(descriptions,'generate',base)
    monkeypatch.setattr(perspectives,'build',pair)
    monkeypatch.setattr(neighbors,'build',contextual)
    bounded=enrichment.resume(tmp_path,max_items=3)
    assert bounded['state']=='budget_exhausted'
    assert sum(v['planned'] for v in bounded['stages'].values())==3
    assert {p:sha(p) for p in files}==before
    result=enrichment.resume(tmp_path)
    assert result['ok']
    assert all(v['verified']==v['eligible'] for v in result['stages'].values())
    assert all(v['planned']==0 for v in enrichment.resume(tmp_path)['stages'].values())
    assert {p:sha(p) for p in files}==before
    assert enrichment.status(tmp_path,exact=True)['state']=='annotation_fingerprints_match'
    (tmp_path/'app.py').write_text('def new(): return 0\n','utf8')
    with pytest.raises(ValueError,match='not verified'):
        enrichment.resume(tmp_path)


def test_guard_stops_checkpoint_on_scope_change(tmp_path):
    g=legacy(tmp_path)
    def guard():raise ValueError('scope changed')
    with pytest.raises(ValueError,match='scope changed'):
        descriptions.generate(g,MODEL,['app.py'],request=model_info,infer=lambda *_:pytest.fail('must not infer'),guard=guard)
    assert not (tmp_path/'.projectmap/out/descriptions.json').exists()


def test_corrupt_cache_and_scope_do_not_expose_details(tmp_path):
    g=legacy(tmp_path)
    put(tmp_path,'.projectmap/out/descriptions.json','private corrupted input')
    report=enrichment.status(tmp_path)
    assert report['layers']['descriptions']['state']=='invalid'
    assert 'private corrupted input' not in json.dumps(report)
    (tmp_path/'.projectmap/release.json').write_text('{}','utf8')
    report=enrichment.status(tmp_path)
    assert report['state']=='blocked' and 'layers' not in report

def test_one_failed_request_keeps_other_batch_results(tmp_path):
    g=legacy(tmp_path)
    # Extra symbol on the same saved source for a three-item batch.
    n=next(n for n in g.nodes.values() if n['kind']=='symbol' and n.get('span'))
    extra=dict(n,id=n['id']+'-extra',label='extra')
    g.nodes[extra['id']]=extra
    expected=[n['label'] for n in g.nodes.values() if n['kind']=='symbol' and n.get('span')]
    def infer(model,prompt):
        if json.loads(prompt)['function']==expected[1]:raise TimeoutError('middle')
        return SENTENCE
    with pytest.raises(TimeoutError):
        descriptions.generate(g,MODEL,['app.py'],request=model_info,infer=infer)
    assert len(descriptions.read_cache(tmp_path)['items'])==2
    assert cached(tmp_path,g,['app.py'])==(3,3,1)


def test_resume_preserves_corrupted_cache(tmp_path):
    g=legacy(tmp_path)
    path=put(tmp_path,'.projectmap/out/descriptions.json','unterminated {')
    before=sha(path)
    with pytest.raises(ValueError,match='unreadable'):
        descriptions.generate(g,MODEL,['app.py'],request=model_info,
                              infer=lambda *_:pytest.fail('must not infer'),preserve_revision=True)
    assert sha(path)==before

def test_budget_preserves_previous_cache_and_orders_code_before_tests(tmp_path):
    g=legacy(tmp_path)
    # Use real source and an extra test file with matching digest, inserted
    # before ordinary symbols so original order is lesser-priority first.
    text='def test_value(): return 1\n'
    put(tmp_path,'tests/test_value.py',text)
    test_node=dict(id='sym:tests/test_value.py::test_value',kind='symbol',path='tests/test_value.py',
                   label='test_value',span=[0,len(text.encode())])
    g.nodes={'test':test_node,'file:tests/test_value.py':dict(kind='file',text_sha256=digest(text)),**g.nodes}
    # IDs must agree with dictionary keys for lookup during priority sorting.
    g.nodes[test_node['id']]=g.nodes.pop('test')
    # Reinsert in deliberately test-first order.
    g.nodes={test_node['id']:g.nodes[test_node['id']],**{k:v for k,v in g.nodes.items() if k!=test_node['id']}}
    paths=['app.py','tests/test_value.py'];calls=[]
    def infer(model,prompt):
        calls.append(json.loads(prompt)['file'])
        return SENTENCE
    assert descriptions.generate(g,MODEL,paths,request=model_info,infer=infer,max_items=1,priority=enrichment.priority)==(1,3,1)
    assert calls==['app.py']
    assert descriptions.generate(g,MODEL,paths,request=model_info,infer=infer,max_items=1,priority=enrichment.priority)==(2,3,1)
    assert calls==['app.py','app.py']
    assert descriptions.generate(g,MODEL,paths,request=model_info,infer=infer,max_items=1,priority=enrichment.priority)==(3,3,1)
    assert calls==['app.py','app.py','tests/test_value.py']
    assert len(descriptions.read_cache(tmp_path)['items'])==3
    assert enrichment.path_group({'path':'vendor/a.c'})=='vendor'
    assert enrichment.path_group({'path':'src/model_gen.go'})=='generated'
