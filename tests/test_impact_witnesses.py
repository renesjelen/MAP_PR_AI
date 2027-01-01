import json
from types import SimpleNamespace
import pytest

from projectmap.freshness import update,sha
from projectmap.impact_witnesses import walk
from projectmap.mcp_server import Graph,handle,tool_impact
from projectmap.release import scoped_graph
from projectmap.task_tools import resolve


def put(root,path,text):
    target=root/path;target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(text,'utf8')
    return target


def fixture(root,scoped=False):
    put(root,'base.py','def target(): return 1\ndef unrelated(): return 2\n')
    put(root,'bridge.py','from base import target\ndef wrap(): return target()\n')
    put(root,'consumer.py','from bridge import wrap\ndef entry(): return wrap()\n')
    put(root,'tests/test_consumer.py','from consumer import entry\ndef test_use(): assert entry()==1\n')
    put(root,'tests/test_unrelated.py','from base import unrelated\ndef test_other(): assert unrelated()==2\n')
    if scoped:
        pins={p:sha(root/p) for p in ('base.py','bridge.py','consumer.py','tests/test_consumer.py')}
        put(root,'.projectmap/release.json',json.dumps({'schema':1,'active':'open','profiles':{'open':{'version':'one','pins':pins}}}))
    assert update(root)==0
    return Graph(root,root/'.projectmap/out/graph.json')


def args(**extra):
    return {'mode':'witnesses','query':'base.py::target','depth':4,'max_tokens':8192,**extra}


@pytest.mark.parametrize('scoped',[False,True])
def test_symbol_witness_preserves_actual_chain_and_never_credits_tests(tmp_path,scoped):
    g=fixture(tmp_path,scoped)
    row=json.loads(tool_impact(g,args()))
    assert row['static_only'] and not row['runtime_verified'] and not row['tests_executed']
    found={v['consumer']:v for v in row['items']}
    chain=found['consumer.py::entry']['witness']
    assert [(e['from_id'],e['to_id']) for e in chain]==[('consumer.py::entry','bridge.py::wrap'),('bridge.py::wrap','base.py::target')]
    assert all(e['basis']=='resolved_static_call' and e['source_state']=='bytes_match' for e in chain)
    assert 'unrelated' not in json.dumps(row)
    assert any(v['test_candidate'] and v['consumer'].startswith('tests/test_consumer.py') for v in row['items'])
    raw=handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'impact','arguments':args()}},g)['result']
    packed=handle({'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'tool_invoke','arguments':{'name':'impact','arguments':args()}}},g,compact_catalog=True)['result']
    assert raw==packed and not raw['isError']
    assert json.loads(raw['content'][0]['text'])==row


def test_paging_and_stale_anchor(tmp_path,monkeypatch):
    g=fixture(tmp_path)
    monkeypatch.setattr('projectmap.impact_witnesses.counter',lambda _:lambda text:len(text.encode('utf8')))
    row=json.loads(tool_impact(g,args(limit=1)))
    assert row['next_offset']==1
    second=json.loads(tool_impact(g,args(limit=1,offset=1,since=row['revision'])))
    assert row['items'][0]['consumer']!=second['items'][0]['consumer']
    with pytest.raises(ValueError,match='page changed'):
        tool_impact(g,args(since='bad'))
    tiny=tool_impact(g,args(max_tokens=384))
    assert len(tiny.encode('utf8'))<=384
    assert isinstance(json.loads(tiny),dict)
    put(tmp_path,'bridge.py','from base import target\ndef wrap(): return target()+1\n')
    changed=json.loads(tool_impact(g,args()))
    assert any(e['source_state']=='changed' for item in changed['items'] for e in item['witness'])
    assert not changed['runtime_verified']


def test_resolved_path_preferred_over_short_heuristic_and_depth_cut():
    nodes={i:{'id':i,'kind':'symbol','path':i+'.py','label':i} for i in ('a','b','c','d')}
    edges=[{'from':'b','to':'a','rel':'calls','how':'local'},
           {'from':'c','to':'b','rel':'calls','how':'import'},
           {'from':'c','to':'a','rel':'calls','how':'unique'},
           {'from':'a','to':'c','rel':'calls','how':'local'},
           {'from':'d','to':'c','rel':'calls','how':'local'}]
    inc={i:[e for e in edges if e['to']==i] for i in nodes}
    g=SimpleNamespace(nodes=nodes,inc=inc)
    rows,bounds=walk(g,nodes['a'],2)
    result={k:(weak,path) for k,weak,path in rows}
    assert not result['c'][0] and len(result['c'][1])==2
    assert result['d'][0] and bounds['depth_boundary']
    assert 'a' not in result


def test_index_equivalence_and_scope_copy(tmp_path):
    g=fixture(tmp_path)
    linear=SimpleNamespace(nodes=g.nodes,find=g.find)
    names=[n['id'].partition(':')[2] for n in g.nodes.values() if n['kind'] in ('file','symbol')]
    for q in names:
        assert resolve(g,q)['id']==resolve(linear,q)['id']
    assert resolve(g,'base.py::target')['id'].startswith('sym:')
    bound=scoped_graph(g,{'pins':{'bridge.py'}})
    # A shallow copy must not consult the warmed, broader exact index.
    with pytest.raises(ValueError):resolve(bound,'base.py::target')
    assert resolve(bound,'bridge.py::wrap')['path']=='bridge.py'
    assert resolve(g,'base.py::target')['path']=='base.py'


def test_exact_name_stays_ambiguous(tmp_path):
    put(tmp_path,'a.py','def same(): return 1\n')
    put(tmp_path,'b.py','def same(): return 2\n')
    assert update(tmp_path)==0
    g=Graph(tmp_path,tmp_path/'.projectmap/out/graph.json')
    with pytest.raises(ValueError):resolve(g,'same')
    assert resolve(g,'a.py::same')['path']=='a.py'
    assert resolve(g,'b.py::same')['path']=='b.py'
