from types import SimpleNamespace
import numpy as np
import pytest

from projectmap.candidates import expand, representations
from projectmap.hybrid import Hybrid, LocalVectors
from projectmap.task_tools import digest


@pytest.mark.parametrize("protected", [set(), {3}, {4}, {3,4}])
def test_expand(protected):
    nodes = [dict(id=i, path="a" if i != 8 else "b") for i in range(9)]
    graph = SimpleNamespace(inc={5:[dict(rel="calls", **{"from":1})]}, out={})
    # 5 has a call edge, 6 matches by name, 7 lacks evidence, 8 is out of scope.
    values = np.array([4,3,2,1,0,0,5,0,6, 2,1,0,0,0,3,4,5,6])
    result = expand(graph, nodes, np.arange(5), protected, {"a"}, values)
    assert result[:3] == [0,1,2] and len(set(result)) == 5
    assert all(result[i] == i for i in protected)
    assert set(result[3:]) == protected | set([5,6][:2-len(protected)])


def test_context(tmp_path):
    text = "é\nfunction makeBox() {}"
    (tmp_path/"a").write_text(text, encoding="utf8")
    n = dict(id="a", label="makeBox", path="a", span=(3,len(text.encode())))
    graph = SimpleNamespace(root=tmp_path, nodes={"file:a":{"text_sha256":digest(text)},
                            "b":{"label":"drawView"}}, inc={"a":[{"from":"b","rel":"calls"}]*2})
    assert representations(graph,[n]) == ["make Box","make Box draw View function makeBox() {}"]
    (tmp_path/"a").write_text("changed")
    with pytest.raises(ValueError):
        representations(graph,[n])


def test_failure_keeps_base(tmp_path, monkeypatch):
    nodes = [dict(id="sym:a::name"+str(i),label="name"+str(i),kind="symbol",path="a",line=1) for i in range(6)]
    g = SimpleNamespace(root=tmp_path,nodes={n["id"]:n for n in nodes},data={"edges":[]},inc={},out={})
    calls = []
    def vectors(texts):
        if len(texts)>7:
            calls.append(1)
            raise OSError
        return np.ones((len(texts),2))
    h = Hybrid(SimpleNamespace(vectors=vectors),lambda:[],{"a"}, candidates=True)
    monkeypatch.setattr(h,"code",lambda graph:[(n,n["label"]) for n in nodes])
    monkeypatch.setattr("projectmap.candidates.representations",lambda *args:["a"]*12)
    assert h.task(g,dict(query="test")) == h.task(g,dict(query="test",mode="leader"))
    assert calls == [1]


def test_vector_cache_batches(tmp_path, monkeypatch):
    v = LocalVectors(tmp_path,"m")
    def request(method,data=None):
        if method=="tags":
            return {"models":[dict(name="m",digest="m1")]}
        return {"embeddings":[[float(i),1] for i in data["input"]]}
    monkeypatch.setattr(v,"request",request)
    keys = list(map(str,range(510)))+["1"]
    values = v.vectors(keys)
    monkeypatch.setattr(v,"request",lambda method,data=None: request(method) if method=="tags" else pytest.fail())
    np.testing.assert_array_equal(values[::-1],v.vectors(keys[::-1]))
