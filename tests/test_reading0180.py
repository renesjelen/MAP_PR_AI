"""Delivery semantics, compatibility and source limits for 0.18."""
import hashlib
import json
import pytest
from projectmap.compact_source import CompactSource
from projectmap.mcp_server import Graph
from projectmap.reading import ReadingClient
from projectmap.task_tools import digest, get_symbol_source


def make(root, text="def f(x):\n    n = x + 1\n    return n\n", part=None):
    path = root/'demo.py'
    path.write_text(text, encoding='utf8', newline='\n')
    body = part or text.rstrip('\n')
    start = text.encode().index(body.encode())
    graph = root/'graph.json'
    graph.write_text(json.dumps(dict(nodes=[
        dict(kind='file',id='file:demo.py',path=path.name,label=path.name,text_sha256=digest(text)),
        dict(kind='symbol',id='symbol:demo.py::f',label='f',path=path.name,line=1,
             end_line=1+body.count('\n'),lang='py',span=[start,start+len(body.encode())])
    ],edges=[])),encoding='utf8')
    return Graph(root,graph), text


def transport(graph, compact=False):
    handler = CompactSource(get_symbol_source) if compact else get_symbol_source
    def rpc(name, **args):
        assert name=='get_symbol_source' and 'session' not in args and 'since' not in args
        return handler(graph, args),False
    return rpc


def accept(client, result):
    assert client.acknowledge(result, result.text)
    assert not client.acknowledge(result, result.text)


@pytest.mark.parametrize('compact',[False,True])
def test_acknowledged_editor_and_source(tmp_path,compact):
    g,text=make(tmp_path)
    c=ReadingClient(transport(g,compact),history='chat')
    a=c.source('f',focus='n =',radius=0)
    assert a.lines==(2,) and not c.acknowledge(a,a.text[:-1])
    b=c.source('f',focus='n =',radius=0)
    assert b.lines==(2,)
    accept(c,b)
    e=c.editor('demo.py',text)
    assert e.lines==(1,3) and e.reused==1 and 'partial' in e.text
    accept(c,e)
    assert c.source('f').view=='unchanged' and c.requests==3
    assert c.source('f',force=True).lines==(1,2,3)
    assert c.editor('demo.py',text,force=True).lines==(1,2,3)
    assert c.editor('other.py',text).lines==(1,2,3)
    assert c.editor('demo.py',text+'# new\n').lines==(1,2,3,4)
    assert 'return n' not in repr(c._seen)


def test_default_and_new_generation(tmp_path):
    g,text=make(tmp_path)
    c=ReadingClient(transport(g))
    a=c.source('f')
    assert a.ticket is None and not c.acknowledge(a,a.text)
    assert c.editor('demo.py',text).lines==a.lines
    c.reset('one')
    a=c.source('f')
    c.reset('one')
    b=c.source('f')
    assert not c.acknowledge(a,a.text)
    accept(c,b)
    c.reset()
    assert c.source('f').lines==a.lines


def test_wrong_owner_and_superseded(tmp_path):
    g,text=make(tmp_path)
    one,two=[ReadingClient(transport(g),history='same',profile=p) for p in ['A','B']]
    a,b=one.source('f'),two.source('f')
    assert not two.acknowledge(a,a.text)
    accept(two,b)
    newer=one.editor('demo.py',text,first=3,count=1)
    assert not one.acknowledge(a,a.text)
    accept(one,newer)
    assert one.source('f').lines==(1,2) and not two.source('f').lines


def test_partial_line_not_shared(tmp_path):
    g,text=make(tmp_path,'before = 0; f = lambda n: n; more = 3\n','f = lambda n: n')
    c=ReadingClient(transport(g),history='one')
    a=c.source('f')
    assert 'fragments=1' in a.text and 'more' not in a.text and not a.ticket
    assert not c.editor('demo.py',text,width=12).ticket
    accept(c,c.editor('demo.py',text))
    assert c.source('f').lines==(1,)


def test_recheck_on_every_hit(tmp_path):
    g,text=make(tmp_path)
    c=ReadingClient(transport(g),history='chat')
    accept(c,c.source('f'))
    assert c.source('f').reused==3
    (tmp_path/'demo.py').write_text(text+'# changed','utf8')
    with pytest.raises(ValueError,match='индекс'):
        c.source('f')
    assert not c._seen and not c._enabled


def test_legacy_and_budget(tmp_path):
    g,text=make(tmp_path)
    old=json.loads(get_symbol_source(g,dict(query='f',max_tokens=512)))
    assert 'file_sha256' not in old and 'fragments' not in old
    row=json.loads(get_symbol_source(g,dict(query='f',with_revision=True)))
    assert row['file_sha256']==hashlib.sha256(text.encode()).hexdigest()
    assert row['lines']==old['lines'] and not row['fragments']
    for extra in [dict(session='s'),dict(with_revision=1),dict(since='n'),dict(signature_only=True)]:
        with pytest.raises(ValueError):
            get_symbol_source(g,dict(dict(query='f',with_revision=True),**extra))
    c=ReadingClient(transport(g),history='chat')
    assert c.source('f',focus='absent').view=='not_found'
    g,_=make(tmp_path,'f = "'+'a'*12000+'"\n')
    a=ReadingClient(transport(g)).source('f',max_tokens=384)
    assert a.view=='line_too_long' and 'blocked_line' in a.text and not a.ticket


def test_pagination_and_bounds(tmp_path):
    g,text=make(tmp_path,'def f():\n'+''.join(f'    a{i} = "кириллица"\n' for i in range(120)))
    c=ReadingClient(transport(g),history='chat',capacity=3)
    got=[]
    offset=0
    while offset is not None:
        a=c.source('f',offset=offset,max_tokens=384)
        assert a.lines and not set(got).intersection(a.lines)
        got.extend(a.lines)
        accept(c,a)
        offset=a.next_offset
    assert sorted(got)==list(range(1,122)) and len(c._seen)==3
    assert c.editor('demo.py',text).lines
    assert c.editor('demo.py',text,first=500).view=='end'


def test_ambiguous_or_no_data_not_delivery(tmp_path):
    c=ReadingClient(lambda *a,**k:('ambiguous',True),history='active')
    assert c.source('f').view=='error' and not c._seen
    for extra in [dict(first=False),dict(count=513),dict(width=0)]:
        with pytest.raises(ValueError):
            c.editor('demo.py','text',**extra)
    with pytest.raises(ValueError):
        ReadingClient(transport(None),history='')
    with pytest.raises(ValueError):
        ReadingClient(transport(None),capacity=-1)


def test_transport_break_forgets_context(tmp_path):
    g,text=make(tmp_path)
    def failed(*a,**kw):
        raise BrokenPipeError
    c=ReadingClient(failed,history='test')
    accept(c,c.editor('demo.py',text))
    with pytest.raises(BrokenPipeError):
        c.source('f')
    assert not c._enabled and not c._seen and c.editor('demo.py',text).lines==(1,2,3)
