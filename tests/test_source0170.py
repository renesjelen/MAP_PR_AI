"""Read the actual MCP content, and keep the original unbounded response stable."""
import json
from pathlib import Path
import pytest
from projectmap.mcp_server import Graph, handle, tool_schemas
from projectmap.budget import counter
from projectmap.task_tools import digest, get_symbol_source
from projectmap import source_window as window

def make(root, body=None, name="demo.py", span=True):
    root.mkdir(exist_ok=True)
    file = root/name
    body = body or 'def demo(x):\n    first = x\n    second = first + 1\n    return second'
    text = '# Пример\n' + body + '\n# НЕ ПОКАЗЫВАТЬ\n'
    file.write_text(text, encoding='utf8', newline='\n')
    symbol = dict(kind="symbol", id="symbol:"+name+"::demo", path=name, label="demo",
                  line=2, end_line=2+body.count('\n'), lang='py', sig="demo(x)")
    if span:
        start = text.encode().index(body.encode())
        symbol['span'] = [start, start+len(body.encode())]
    graph = root/'graph.json'
    graph.write_text(json.dumps(dict(nodes=[
        dict(kind='file',id='file:'+name,path=name,label=name,text_sha256=digest(text)),symbol
    ], edges=[])),encoding='utf8')
    return Graph(root,graph)

def ask(g, **kwargs):
    args=dict(query='demo',max_tokens=512)
    args.update(kwargs)
    msg=dict(jsonrpc='2.0', id=12,method='tools/call',
             params=dict(name='get_symbol_source',arguments=args))
    result=handle(msg,g)
    assert 'result' in result and not result['result']['isError'],result
    text=result['result']['content'][0]['text']
    assert counter(g.root)(text)<=args['max_tokens']
    assert 'НЕ ПОКАЗЫВАТЬ' not in text
    return json.loads(text)

def test_previous_modes_and_schema(tmp_path):
    g=make(tmp_path)
    assert get_symbol_source(g,dict(query='demo')) == 'demo.py:2-5\ndef demo(x):\n    first = x\n    second = first + 1\n    return second'
    assert get_symbol_source(g,dict(query='demo',signature_only=True))=='demo(x)'
    schema=next(t for t in tool_schemas() if t['name']=='get_symbol_source')['inputSchema']
    assert schema['required']==['query'] and set(window.OPTIONS)<=set(schema['properties'])
    assert 'receipt' not in ask(g)
    with pytest.raises(ValueError):get_symbol_source(g,dict(query='demo',signature_only=True,focus='first'))

@pytest.mark.parametrize('span',[True,False])
def test_line_numbers_literal_and_clamping(tmp_path,span):
    g=make(tmp_path,'def demo(x):\n    print("[.*] Привет")\n    return x',span=span)
    r=ask(g,focus='[.*]',radius=0)
    assert r['matches']==1 and r['lines']==[[3,'    print("[.*] Привет")']]
    assert r['span']==[2,4] and r['partial'] and not r['remaining']
    assert ask(g,focus='(.*)')['view']=='not_found'
    assert not ask(g,focus='return',radius=6)['partial']

def test_overlap_resume_and_reset(tmp_path):
    g=make(tmp_path)
    a=ask(g,session='A',focus='first =',radius=1)
    assert [i for i,_ in a['lines']]==[2,3,4]
    b=ask(g,session='A',since=a['receipt'],focus='return',radius=1)
    assert b['reused']==1 and b['lines']==[[5,'    return second']]
    c=ask(g,session='A',since=b['receipt'])
    assert c['view']=='unchanged' and not c['lines'] and c['reused']==4
    other=ask(g,session='B',since=b['receipt'])
    assert other['reset'] and other['lines']==ask(g)['lines']
    assert ask(g,session='A',since='broken')['reset']
    assert ask(make(tmp_path/'other'),session='A',since=b['receipt'])['reset']
    for extra in [dict(profile='a'),dict(profile='b')]:
        assert json.loads(get_symbol_source(g,dict(query='demo',session='A',since=b['receipt'],**extra)))['reset']

def test_stale_before_reindex_and_after(tmp_path):
    g=make(tmp_path)
    a=ask(g,session='a')
    (tmp_path/'demo.py').write_text('def demo(): return 42\n','utf8')
    with pytest.raises(ValueError,match='индекс'):
        get_symbol_source(g,dict(query='demo',session='a',since=a['receipt']))
    b=ask(make(tmp_path,'def demo(): return 42'),session='a',since=a['receipt'])
    assert b['reset'] and b['lines']==[[2,'def demo(): return 42']]

def test_cannot_read_other_profile_or_bad_span(tmp_path):
    g=make(tmp_path)
    g.profile_paths=set()
    with pytest.raises(ValueError):get_symbol_source(g,dict(query='demo',max_tokens=384))
    del g.profile_paths
    g.nodes['symbol:demo.py::demo']['span']=[0,999999999]
    with pytest.raises(ValueError):get_symbol_source(g,dict(query='demo',max_tokens=384))

def test_full_pagination_with_utf8_budget(tmp_path,monkeypatch):
    monkeypatch.setattr(window,'counter',lambda root:lambda s:len(s.encode()))
    lines=['def demo():']+[f'    a{i} = "Пример №{i}"' for i in range(84)]
    lines+=['    try:','        clear()','    except OSError:', '        fail()','    return 3']
    g=make(tmp_path,'\n'.join(lines))
    pos=0
    values={}
    while pos is not None:
        row=ask(g,max_tokens=384,offset=pos)
        assert row['unit']=='bytes' and len(window.wire(row).encode())<=384
        assert row['view']=='source'
        assert row['next_offset'] is None or row['next_offset']>pos
        assert not set(values).intersection(dict(row['lines']))
        values.update(row['lines'])
        pos=row['next_offset']
    assert values==dict(enumerate(lines,2))

def test_priority_and_receipt_only_for_shown_lines(tmp_path):
    lines=['def demo():']+['    value = 12345']*140+['    try:', '        finish()', '    except OSError:', '        pass','    return']
    g=make(tmp_path,'\n'.join(lines))
    a=ask(g,max_tokens=512,session='a')
    assert all(x in dict(a['lines']).values() for x in lines[-4:])
    assert a['remaining'] and a['next_offset']
    b=ask(g,session='a',since=a['receipt'],focus='value',radius=0)
    assert not set(dict(a['lines'])).intersection(dict(b['lines']))
    assert b['matches']==140

def test_long_line_and_invalid_options(tmp_path):
    g=make(tmp_path,'def demo():\n    # '+('x'*40000)+'\n    return 1')
    r=ask(g,focus='xxx',radius=0,max_tokens=384)
    assert r['view']=='line_too_long' and r['blocked_line']==3 and not r['lines']
    assert ask(g,focus='return',radius=0)['lines'][0][0]==4
    for extra in [dict(focus=' '),dict(radius=1),dict(since='token'),dict(session=' '),
                  dict(focus='a\nb'),dict(focus='z'*161),dict(offset=80),dict(max_tokens=True)]:
        with pytest.raises(ValueError):get_symbol_source(g,dict(query='demo',**extra))

def test_sparse_receipt_never_claims_hidden_lines(tmp_path):
    g=make(tmp_path,'def demo():\n'+'\n'.join('    a()' if i%2 else '    b()' for i in range(60)))
    a=ask(g,session='x',focus='a()',radius=0,max_tokens=2048)
    assert a['receipt_partial'] and len(a['receipt'])<=600
    b=ask(g,session='x',since=a['receipt'],focus='b()',radius=0,max_tokens=2048)
    assert b['reused']==0 and len(b['lines'])==30
