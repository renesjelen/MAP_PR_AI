"""Synthetic tests for the optional alternate views."""
from types import SimpleNamespace
import numpy as np
import pytest
from projectmap.perspectives import PerspectiveSearch, build, pair_ok, CACHE
from projectmap.descriptions import generate, read_cache
from projectmap.task_tools import digest

PAIR = "Собирает информацию на экране | Возвращает массив строк"


@pytest.mark.parametrize("bad", [None, "", "Нет разделителя", " | Пустое начало", PAIR+" | ещё", "Повтор фразы | Повтор фразы"])
def test_bad_pair(bad):
    assert not pair_ok(bad)


def test_separate_caches(tmp_path, monkeypatch):
    (tmp_path/".projectmap/out").mkdir(parents=True)
    (tmp_path/"a").write_text("abc")
    n = dict(id="x", label="example", kind="symbol", path="a", span=(0,3))
    g = SimpleNamespace(root=tmp_path,nodes={"x":n, "file:a":dict(kind="file",text_sha256=digest("abc"))},
                        inc={},out={},data={})
    def request(route):
        return dict(models=[dict(key="m",size_bytes=3,loaded_instances=[dict(id="m")])])
    def local_generate(*args, **kwargs):
        return generate(*args, request=request, **kwargs)
    monkeypatch.setattr("projectmap.perspectives.generate", local_generate)
    monkeypatch.setattr("projectmap.perspectives.infer", lambda model, prompt:PAIR)
    assert generate(g,"m",["a"],request,lambda *_:"Собирает данные.") == (1,1,1)
    original = read_cache(tmp_path)
    assert build(g,"m",["a"]) == (1,1,1)
    assert build(g,"m",["a"]) == (1,1,0)
    assert read_cache(tmp_path,CACHE)["items"]["x"]["text"] == PAIR
    assert original == read_cache(tmp_path)
    (tmp_path/"a").write_text("xyz")
    g.nodes["file:a"]["text_sha256"] = digest("xyz")
    assert build(g,"m",["a"]) == (1,1,1)


def test_fallback(tmp_path):
    g = SimpleNamespace(root=tmp_path,data={})
    best = [1,2,3,4,0]
    search = PerspectiveSearch("m")
    assert search.apply(g,[],None,"query",best,[],[],True) is best
    folder = tmp_path/".projectmap/out"
    folder.mkdir(parents=True)
    (folder/CACHE).write_text("{}")
    assert search.apply(g,[dict(id="x")],None,"query",best,[0],[],True) is best

def test_votes_and_scope():
    from projectmap.perspectives import fuse
    best = [0,1,2,3,4]
    # The strongest score belongs to a different project scope.
    values = np.array([4,3,2,1,0,10,5,6,7,8,100], dtype=float)
    assert fuse(best,range(10),[values]) is best
    assert fuse(best,range(10),[values]*6) == [0,1,2,3,5]
    assert fuse(best,range(10),[-values]*6) is best
    values[3] = np.nan
    assert fuse(best,range(10),[values]*6) is best


def test_fusion_retains_head_and_unique_hits():
    from projectmap.perspectives import fuse
    rng = np.random.default_rng(42)
    for _ in range(100):
        best = rng.permutation(16)[:5].tolist()
        result = fuse(best, range(16), list(rng.normal(size=(6,16))))
        assert result[:3] == best[:3]
        assert len(set(result)) == 5
        assert len(set(result) - set(best)) <= 1
