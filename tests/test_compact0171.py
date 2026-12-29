from pathlib import Path
from types import SimpleNamespace
import pytest
from projectmap.compact_source import CompactSource, enable
from projectmap.task_tools import digest, get_symbol_source
from projectmap.budget import counter
from projectmap.mcp_server import Graph
import json

@pytest.fixture
def graph(tmp_path):
    p=tmp_path/'calc.py'
    s='def calc():\n    start = 2\n    cost = start + 3\n    print(cost)\n    return cost\n'
    p.write_text(s,'utf8')
    path=tmp_path/'fixture.json'
    path.write_text(json.dumps(dict(nodes=[
        dict(kind='file',id='file:calc.py',label=p.name,path=p.name,text_sha256=digest(s)),
        dict(kind='symbol',id='symbol:calc.py::calc',label='calc',path=p.name,line=1,end_line=5,lang='py')
    ],edges=[])),'utf8')
    return Graph(tmp_path,path)

def test_client_only_intersections(graph):
    read=CompactSource(get_symbol_source)
    args=dict(query='calc',session='u',max_tokens=512,radius=1)
    first=read(graph,dict(args,focus='start ='))
    assert 'receipt' not in first and 'start = 2' in first and 'partial' in first and '1 def' in first
    second=read(graph,dict(args,focus='print'))
    assert 'reused=1' in second and 'cost = start' not in second and '5     return cost' in second
    assert 'unchanged' in read(graph,dict(args,focus='print'))
    assert 'start = 2' in read(graph,dict(args,focus='start =',session='v'))
    assert 'start = 2' in read(graph,dict(args,focus='start ='))
    assert 'start = 2' in CompactSource(get_symbol_source)(graph,dict(args,focus='start ='))
    assert all('start' not in v and 'calc' not in v for v in read.receipts.values())

def test_legacy_and_no_session_always_fresh(graph):
    read=CompactSource(get_symbol_source)
    args=dict(query='calc',max_tokens=512)
    orig=get_symbol_source(graph,dict(query='calc'))
    assert read(graph,args)==read(graph,args)==read(graph,dict(query='calc'))==orig
    assert not read.receipts
    assert read(graph,dict(args,session='a'))==orig
    assert 'unchanged' in read(graph,dict(args,session='a'))
    assert read(graph,args)==orig
    assert read(graph,dict(args,session='a'))==orig
    assert read(graph,dict(args,session='a',profile='v2'))==orig

def test_stale_file_not_hidden(graph):
    read=CompactSource(get_symbol_source)
    args=dict(query='calc',session='u',max_tokens=384)
    read(graph,args)
    (graph.root/'calc.py').write_text('pass\n','utf8')
    with pytest.raises(ValueError,match='индекс'):read(graph,args)
    assert not read.receipts
    with pytest.raises(ValueError):read(graph,dict(args,since='bad'))

def test_local_schema_and_budget(graph):
    props=dict(query={},since={},session={})
    fake=SimpleNamespace(TOOLS=[('get_symbol_source','old',props)],HANDLERS=dict(get_symbol_source=get_symbol_source))
    enable(fake)
    assert 'since' in props and 'since' not in fake.TOOLS[0][2]
    for focus in ['start','absent']:
        s=fake.HANDLERS['get_symbol_source'](graph,dict(query='calc',focus=focus,max_tokens=384,session='a'))
        assert 'receipt' not in s and counter(graph.root)(s)<=384
    assert 'not_found' in s

def test_bounded_and_no_hidden_rows_after_eviction(graph):
    def forward(g,args):return get_symbol_source(g,dict(args,query='calc'))
    read=CompactSource(forward)
    for i in range(129):
        assert 'def calc' in read(graph,dict(query=str(i),session='u',max_tokens=512))
    assert len(read.receipts)==128
    assert 'def calc' in read(graph,dict(query='0',session='u',max_tokens=512))
