"""Independent development regressions for NAV-01/02. No closed questions."""
import json
from pathlib import Path
import types
from types import SimpleNamespace
import pytest

from projectmap import observed as obs
from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.task_tools import get_symbol_source


def prepared(root, files):
    for name, body in files.items():
        p=root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(body,'utf8')
    graph=root/'.projectmap/out/graph.json'
    graph.parent.mkdir(parents=True)
    graph.write_text(json.dumps(build_graph(root,history_limit=0)),'utf8')
    return Graph(root,graph)


def capture(g,name,scenario):
    with obs.Capture(g.root) as c:
        scenario()
    p=g.root/'.projectmap'/name
    c.save(p)
    obs.command(g.root,SimpleNamespace(detach=False,status=False,attach=p,at=None))
    return c


def load(g,path):
    m=types.ModuleType(path.removesuffix('.py').replace('/','.'))
    exec(compile((g.root/path).read_bytes(),str(g.root/path),'exec',dont_inherit=True),m.__dict__)
    return m


def answer(g,**args):
    return json.loads(get_symbol_source(g,dict(max_tokens=512,**args)))


SOURCE="""class Base:
    def __init__(self):
        pass
    def send(self):
        return 1
class Child(Base):
    def __init__(self):
        Base.__init__(self)
    def send(self):
        return 2
    def direct(self):
        return Base.send(self)
class Rival:
    def send(self):
        return 3
def dispatch(obj):
    return obj.send()
def mistaken(owner, obj):
    return owner.send(obj)
"""


def test_explicit_constructor_actual_owner_not_override(tmp_path):
    g=prepared(tmp_path,{'actors.py':SOURCE})
    m=load(g,'actors.py')
    c=capture(g,'owner.json',lambda: (m.Child(),m.Child().direct()))
    target=answer(g,at='actors.py:8',query='Base.__init__',receiver='actors.Child')
    assert target['span'][0]==2 and target['observed']['receiver']=='actors.Child'
    target=answer(g,at='actors.py:12',query='Base.send',receiver='actors.Child')
    assert target['span'][0]==4
    assert {row[6] for row in c.report['events']} >= {2,4}
    with pytest.raises(ValueError):
        answer(g,at='actors.py:8',query='Base.__init__',receiver='actors.Rival')


def test_direct_class_argument_requires_actual_owner_mro(tmp_path):
    g=prepared(tmp_path,{'actors.py':SOURCE})
    m=load(g,'actors.py')
    # Python permits a foreign object as explicit self. It is not true class
    # dispatch and must not become an observation for that receiver.
    with obs.Capture(g.root) as c:
        m.mistaken(m.Base,m.Rival())
        m.dispatch(m.Rival())
    assert all(not (row[1]==19 and row[3]=='owner.send') for row in c.report['events'])
    assert any(row[3]=='obj.send' for row in c.report['events'])


@pytest.mark.parametrize('site',range(14))
def test_fourteen_independent_competing_sites(tmp_path,site):
    body='''class First:
    def run(self):
        return 1
class Second(First):
    def run(self):
        return 2
class Unseen(First):
    def run(self):
        return 3
'''
    for i in range(14):
        body+=f'def dispatch{i}(obj):\n    return obj.run()\n'
    g=prepared(tmp_path,{'competition.py':body})
    m=load(g,'competition.py')
    f=getattr(m,f'dispatch{site}')
    c=capture(g,'known.json',lambda: (f(m.First()),f(m.Second())))
    args=dict(at=f'competition.py:{11+2*site}',query='obj.run')
    a=answer(g,**args,receiver='competition.First')
    b=answer(g,**args,receiver='competition.Second')
    assert [a['span'][0],b['span'][0]]==[2,5]
    with pytest.raises(ValueError):
        answer(g,**args,receiver='competition.Unseen')
    with pytest.raises(ValueError):
        answer(g,**args)


def get_explore(g,**args):
    from projectmap.explore import explore
    return json.loads(explore(g,args))


def test_explore_confirmed_position_and_same_snapshot(tmp_path):
    g=prepared(tmp_path,{'left.py':'def save():\n    return 7\n','right.py':'from left import save\n\ndef go():\n    return save()\n'})
    row=get_explore(g,at='right.py:4')
    assert row['status']=='confirmed'
    assert row['target']['path']=='left.py'
    result=json.loads(get_symbol_source(g,row['source_request']))
    assert result['path']==row['target']['path']
    assert result['span']==row['target']['span']
    assert result['file_sha256']==row['target']['file_sha256']
    (g.root/'right.py').write_text('pass\n','utf8')
    assert get_explore(g,at='right.py:4')['status']=='stale'
    with pytest.raises(ValueError):get_symbol_source(g,row['source_request'])


def test_explore_exact_ambiguity_hypothesis_not_found_blocked(tmp_path):
    g=prepared(tmp_path,{'left.py':'def save():\n    """Save an object safely."""\n    return 1\n','right.py':'def save():\n    return 2\n'})
    row=get_explore(g,query='left.py::save')
    assert row['status']=='confirmed' and row['target']['span']==[1,3]
    assert get_explore(g,query='save')['status']=='ambiguous'
    row=get_explore(g,query='how save object safely')
    assert row['status']=='hypothesis' and row['alternatives'][0]['path']=='left.py'
    assert 'source_request' not in row
    assert get_explore(g,query='zzzxxyyxxyy')['status']=='not_found'
    assert get_explore(g,at='../private.py:1')['status']=='blocked'
    profile=scoped_graph(g,{'pins':['left.py']})
    row=get_explore(profile,query='right.py::save')
    assert row['status']=='blocked' and 'alternatives' in row and not row['alternatives']


def test_explore_multi_calls_same_line_refuse(tmp_path):
    g=prepared(tmp_path,{'left.py':'def save(): return 1\ndef find(): return 2\n','right.py':'from left import save, find\n\ndef run(): return save(), find()\n'})
    row=get_explore(g,at='right.py:3')
    assert row['status']=='ambiguous'
    assert {x['query'] for x in row['alternatives']}=={'save','find'}
    assert get_explore(g,at='right.py:3',query='save')['status']=='confirmed'


def test_index_does_not_execute_module(tmp_path):
    marker=tmp_path/'side-effect.marker'
    source='from pathlib import Path\nPath('+repr(str(marker))+').write_text("NOT FROM INDEX")\ndef run(): return 42\n'
    g=prepared(tmp_path,{'sideeffect.py':source})
    assert not marker.exists()
    assert get_explore(g,query='sideeffect.py::run')['status']=='confirmed'
    assert not marker.exists()
