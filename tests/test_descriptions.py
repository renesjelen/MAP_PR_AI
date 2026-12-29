import json
from types import SimpleNamespace

import pytest

from projectmap.config import parse_config
from projectmap.descriptions import cache_path, fresh, generate, refresh
from projectmap.task_tools import digest


@pytest.fixture
def graph(tmp_path):
    (tmp_path / ".projectmap/out").mkdir(parents=True)
    nodes = {k: dict(id=k, label=k, path="test.js", span=(i*2, i*2+2), kind="symbol")
             for i, k in enumerate(["first", "second"])}
    nodes["file:test.js"] = dict(kind="file", text_sha256=digest("аб"))
    (tmp_path/"test.js").write_text("аб", encoding="utf8")
    return SimpleNamespace(root=tmp_path, nodes=nodes, inc={}, out={})


def models(route):
    assert route == "api/v1/models"
    return dict(models=[dict(key="local", size_bytes=1234, loaded_instances=[dict(id="local")])])


def run(graph, model_list=models):
    return generate(graph, "local", ["test.js"], model_list,
                    lambda model, prompt: "Действие функции " + json.loads(prompt)["function"])


def test_incremental(graph):
    assert run(graph) == (2, 2, 2)
    path = cache_path(graph.root)
    timestamp = path.stat().st_mtime_ns
    assert run(graph) == (2, 2, 0)
    assert timestamp == path.stat().st_mtime_ns
    assert "аб" not in path.read_text(encoding="utf8")
    nodes = list(graph.nodes.values())
    (graph.root/"test.js").write_text("ав", encoding="utf8")
    graph.nodes["file:test.js"]["text_sha256"] = digest("ав")
    assert set(fresh(graph, nodes, "local")) == {"first"}
    assert run(graph) == (2, 2, 1)
    graph.inc["first"] = [{"from":"second","rel":"calls"}]
    assert set(fresh(graph, nodes, "local")) == {"second"}
    assert run(graph) == (2, 2, 1)
    assert not fresh(graph, nodes, "other")
    def updated(route):
        info = models(route)
        info["models"][0]["size_bytes"] += 1
        return info
    assert run(graph, updated) == (2, 2, 2)


def test_corrupt_and_unavailable(graph, monkeypatch, capsys):
    cache_path(graph.root).write_text("{")
    assert fresh(graph, list(graph.nodes.values()), "local") == {}
    assert run(graph) == (2, 2, 2)
    def unavailable(*args):
        raise TimeoutError
    monkeypatch.setattr("projectmap.descriptions.generate", unavailable)
    cfg = parse_config({"descriptions": {"model":"local","paths":["test.js"]}})
    refresh(graph, cfg)
    assert capsys.readouterr().out == ""
    assert len(fresh(graph, list(graph.nodes.values()), "local")) == 2


def test_reject_inactive(graph):
    with pytest.raises(ValueError):
        run(graph, lambda _: dict(models=[]))
    assert not cache_path(graph.root).exists()
    assert not parse_config({}).description_model


def test_retry_empty(graph):
    def infer(model, prompt):
        return "Обрабатывает данные." if prompt.startswith("Опиши") else ""
    assert generate(graph, "local", ["test.js"], models, infer) == (2,2,2)


def test_refine():
    from projectmap.descriptions import refine
    best = [0,1,2,3,4]
    plain = [.6,.5,.4,.3,.2,.7,.1]
    named = [.1,.4,.3,.5,.2,.6,.7]
    assert refine(best, set(), plain, named) == [0,1,2,3,5]
    assert refine(best, {4}, plain, named) == best
    plain[5] = .601
    assert refine(best, set(), plain, named) == best
    named[5] = .8
    assert refine(best, set(), plain, named) == [0,1,2,3,5]
    named[5] = .05
    plain[5] = .95
    assert refine(best, set(), plain, named) == best


def test_search_without_active_generator(graph):
    from projectmap.descriptions import SummarySearch
    graph.data = {}
    search = SummarySearch("local")
    best = [0,1,2,3,4]
    nodes = list(graph.nodes.values())[:2]
    assert run(graph) == (2, 2, 2)
    assert search.apply(graph, nodes, None, "test", best, set(), {"test.js"}) is best
    assert len(search.data) == 2
    cache_path(graph.root).write_text("{}")
    graph.data = {}
    assert search.apply(graph, nodes, None, "test", best, set(), {"test.js"}) is best
    assert search.data == {}
