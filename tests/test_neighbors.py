"""Directed context, cache dependencies and isolation from search labels."""
import json
from types import SimpleNamespace
import pytest
from projectmap import neighbors
from projectmap.descriptions import generate, read_cache
from projectmap.task_tools import digest


@pytest.fixture
def graph(tmp_path):
    (tmp_path/".projectmap/out").mkdir(parents=True)
    (tmp_path/"a").write_text("abcd", encoding="utf8")
    nodes = {k:dict(id=k,label=k,kind="symbol",path="a",span=(i,i+1))
             for i,k in enumerate("abcd")}
    nodes["file:a"] = dict(kind="file",text_sha256=digest("abcd"))
    g = SimpleNamespace(root=tmp_path,nodes=nodes,inc={},out={},data={})
    for src,dst in [("a","b"),("b","c"),("a","b"),("b","b")]:
        e = {"from":src,"to":dst,"rel":"calls"}
        g.inc.setdefault(dst,[]).append(e)
        g.out.setdefault(src,[]).append(e)
    return g


def request(route):
    return dict(models=[dict(key="m",size_bytes=3,loaded_instances=[dict(id="m")])])


def seed(g):
    return generate(g,"m",["a"],request,lambda _,s:"Описание функции "+json.loads(s)["function"])


def test_one_hop(graph,monkeypatch):
    assert seed(graph)==(4,4,4)
    seen = {}
    def infer(model, prompt):
        data = json.loads(prompt)
        seen[data["function"]] = data["neighbor_context"]
        return "Контекст функции " + data["function"]
    def offline(*args, **kwargs):
        return generate(*args,request=request,infer=infer,**kwargs)
    monkeypatch.setattr(neighbors,"generate",offline)
    assert neighbors.build(graph,"m",["a"]) == (3,3,3)
    assert set(seen) == set("abc")
    assert seen["b"]["called_by"] == [{"function":"a","description":"Описание функции a"}]
    assert seen["b"]["invokes"] == [{"function":"c","description":"Описание функции c"}]
    assert "Описание функции c" not in str(seen["a"])
    assert neighbors.build(graph,"m",["a"]) == (3,3,0)
    data = read_cache(graph.root)
    data["items"]["a"]["text"] = "Изменённое описание функции"
    (graph.root/".projectmap/out/descriptions.json").write_text(json.dumps(data))
    seen.clear()
    assert neighbors.build(graph,"m",["a"]) == (3,3,1)
    assert list(seen) == ["b"]


def test_stale_input(graph):
    with pytest.raises(ValueError):
        list(neighbors.entries(graph,list(graph.nodes.values())[:4], model="m"))


def test_only_call_edges_and_bounded_selection(graph):
    graph.nodes.update({str(i):dict(label=str(i)) for i in range(10)})
    graph.inc["b"] = [{"from":str(i),"rel":"calls" if i else "defines"} for i in range(10)]
    summaries = {str(i):"Описание функции" for i in range(10)}
    first = neighbors.peers(graph,"b",summaries,True)
    graph.inc["b"].reverse()
    assert len(first)==3 and first==neighbors.peers(graph,"b",summaries,True)
    assert all(p["function"]!="0" for p in first)


def test_missing_cache_is_noop(graph):
    from projectmap.neighbors import NeighborSearch
    order = [4,2,1,3,0]
    assert NeighborSearch("local").apply(graph,[],None,"lookup",order,[],None) is order


def test_ignore_isolated_node(graph):
    seed(graph)
    result = list(neighbors.entries(graph,list(graph.nodes.values())[:4], model="m"))
    assert [key for key,_,_ in result] == ["a","b","c"]


def test_disabled_by_default():
    from projectmap.config import parse_config
    assert not parse_config({}).description_neighbors
    assert parse_config({"descriptions":{"neighbors":True}}).description_neighbors

def test_consensus_and_control():
    import numpy as np
    from projectmap.neighbors import adjust
    best = [0,1,2,3,4]
    before = np.array([[.4,.7,.5,.3,.2,.71]]*2)
    after = np.array([[.4,.6,.5,.3,.2,.81]]*2)
    assert adjust(best,before,before) == best
    assert adjust(best,before,after) == [0,5,1,2,3]
    after[0,5] = .61
    assert adjust(best,before,after) == best
    after[0,5] = .95
    before[0,5] = .65
    assert adjust(best,before,after) == best
    after[1,5] = np.nan
    assert adjust(best,before,after) == best


def test_stable_and_scoped():
    import numpy as np
    from projectmap.neighbors import adjust
    rng = np.random.default_rng(23)
    best = [3,0,1,4,2]
    tied = np.ones((2,6))
    assert adjust(best,tied,tied) == best
    for _ in range(100):
        v = rng.random((4,10))
        v[:,7:] = -np.inf
        result = adjust(best,v[:2],v[2:])
        assert result[0]==best[0] and len(set(result))==5
        assert set(best[:3]).issubset(result)
        assert len(set(result)-set(best))<=1 and max(result)<7
