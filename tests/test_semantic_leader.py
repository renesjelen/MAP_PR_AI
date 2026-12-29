"""Agreement, stability, budget and fallback checks with synthetic data."""
from types import SimpleNamespace
import numpy as np
import pytest
from projectmap.descriptions import semantic_leader, SummarySearch

ORDER = np.array([4, 0, 5, 1, 3])
LABELS = {i:f"label {i}" for i in ORDER}
SIM = [.5, .4, .99, .9, .45, .55]


@pytest.mark.parametrize("position", range(5))
def test_preserve_other_positions(position):
    def score(query, items):
        assert query == "lookup" and items == [LABELS[i] for i in ORDER]
        return [4 if j == position else 0 for j in range(5)]
    values = np.zeros(6)
    values[ORDER[position]] = 1
    result = semantic_leader(ORDER, values, values, "lookup", LABELS, score)
    assert list(result) == [ORDER[position]] + [i for i in ORDER if i != ORDER[position]]


@pytest.mark.parametrize("response", [[], None, [0,0,0,0,2.9], [1,1,1,1,1],
                                      [0,0,5,0,0], [0,0,0,0,float("inf")]])
def test_invalid_or_uncertain(response):
    assert semantic_leader(ORDER,SIM,SIM,"q",LABELS,lambda *_:response) is ORDER


def test_skip_and_timeout():
    def unavailable(*_):
        raise TimeoutError
    assert semantic_leader(ORDER,SIM,SIM,"q",LABELS,unavailable) is ORDER
    for other in [[.89,.1,.1,.9,.1,.2], [1,0,0,0,0,0]]:
        for a,b in [(SIM,other),(other,SIM)]:
            assert semantic_leader(ORDER,a,b,"q",LABELS,lambda *_:pytest.fail()) is ORDER


def test_budget_after_refine(tmp_path):
    out = tmp_path/".projectmap/out"
    out.mkdir(parents=True)
    (out/"descriptions.json").write_text("{}")
    g = SimpleNamespace(root=tmp_path,data={})
    search = SummarySearch("test")
    search.graph, search.stamp = g.data, (out/"descriptions.json").stat().st_mtime_ns
    search.data = {i:"summary" for i in range(6)}
    nodes = [dict(id=i,path="a",label=str(i)) for i in range(6)]
    v = SimpleNamespace(vectors=lambda _:np.array([1]+SIM+SIM)[:,None])
    args = (g,nodes,v,"query",ORDER,set(),{"a"})
    refined = search.apply(*args)
    assert 2 in refined
    def score(_, items):
        return [5 if name.startswith("2 ") else 0 for name in items]
    assert search.apply(*args,scorer=score)[0] == 2
    assert list(search.apply(*args,scorer=score,fits=lambda order:order[0]!=2)) == list(refined)
