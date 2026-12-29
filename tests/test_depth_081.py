from copy import deepcopy
from types import SimpleNamespace
import numpy as np
from projectmap import mcp_server
from projectmap.hybrid import Hybrid
from projectmap.budget import counter
from projectmap.portable import configure


def model(tmp_path, monkeypatch, n=14):
    nodes=[dict(id=f"sym:f{i}",path="archive.py" if i==5 else "file.py",
                label=f"item{i}",kind="symbol",line=i+1) for i in range(n)]
    graph=SimpleNamespace(root=tmp_path,nodes={node['id']:node for node in nodes},
                          data={'edges':[]},inc={},out={})
    batches=[]
    def vectors(texts):
        batches.append(len(texts))
        return np.array([[1.0]]+[[1-i*.04] for i in range(n)])
    h=Hybrid(SimpleNamespace(vectors=vectors),lambda:[],{'file.py','archive.py'},secondary={'archive.py'})
    monkeypatch.setattr(h,'code',lambda g:[(node,node['label']) for node in nodes])
    return graph,h,batches


def test_depth_does_not_replace_first_five(tmp_path,monkeypatch):
    g,h,calls=model(tmp_path,monkeypatch)
    args=dict(query='lookup',max_tokens=512)
    standard=h.task(g,args)
    assert h.task(g,dict(args,limit=5))==standard
    ten=h.task(g,dict(args,limit=10)).splitlines()
    assert ten[:5]==standard.splitlines()
    assert len(ten)==len(set(ten))==10
    assert ten[5:] == [f'file.py:{i+1} item{i}' for i in range(6,11)]
    assert h.task(g,dict(args,limit=7)).splitlines()==ten[:7]
    assert calls==[15]*4


def test_small_and_budget(tmp_path,monkeypatch):
    for n in (3,6,14):
        g,h,_=model(tmp_path,monkeypatch,n)
        args=dict(query='lookup',limit=10)
        wide=h.task(g,args)
        assert len(wide.splitlines())<=min(n,10)
        tight=h.task(g,dict(args,max_tokens=64))
        assert counter(g.root)(tight)<=64
        assert wide.startswith(tight.removesuffix('…'))


def test_no_vectors_and_exact_names(tmp_path,monkeypatch):
    g,h,calls=model(tmp_path,monkeypatch)
    monkeypatch.setattr('projectmap.hybrid.task_context',lambda g,a:'lexical')
    assert h.task(g,dict(query='item1',limit=10))=='lexical'
    assert h.task(g,dict(query='foo',mode='lexical',limit=10))=='lexical'
    assert not calls
    def unavailable(texts):
        raise OSError('offline')
    h.vectors.vectors=unavailable
    assert h.task(g,dict(query='lookup',limit=10))=='Без BGE-M3\nlexical'


def test_tool_contract(tmp_path,monkeypatch):
    # The portable entry point changes process-global registrations. Give it a
    # private copy so subsequent core MCP tests see the original server.
    for attr in ('SERVER_NAME','TOOLS','HANDLERS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    api=configure(tmp_path,None)
    schema=next(t['inputSchema'] for t in api.tool_schemas() if t['name']=='task_context')
    field=schema['properties']['limit']
    assert field['default']==5 and 'limit' not in schema['required']
    for value in (5,8,10):
        assert api._valid(value,field)
    for value in (True,4,11,'10',None,5.5):
        assert not api._valid(value,field)
