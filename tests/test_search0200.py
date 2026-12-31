"""Lexical ranking, exact names and scoped results without external services."""
import json
import pytest

from projectmap.budget import counter
from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.task_tools import task_context


@pytest.fixture
def graph(tmp_path):
    files = {
        "client.py": "def renewAccessToken():\n    return 'Продление срока доступа'\n",
        "orders.py": "def show():\n    return 'Список поставщиков'\n",
        "vault.py": "def render():\n    return 'Архив квитанций'\n",
        "service.py": "def dispatch():\n    return 'Проверены хеши документов и отчёты'\n",
        "other.py": "def dispatch():\n    return 'Журнал сети'\n",
    }
    for path, text in files.items():
        (tmp_path / path).write_text(text, encoding="utf8")
    index = tmp_path / ".projectmap/out/graph.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps(build_graph(tmp_path, history_limit=0)), encoding="utf8")
    return Graph(tmp_path, index)


def ask(g, q, budget=300, **extra):
    result = task_context(g, dict(query=q, max_tokens=budget, **extra))
    assert counter(g.root)(result) <= budget
    return result


def test_questions_and_exact_name(graph):
    assert ask(graph, "Where to renew access tokens?").startswith("client.py:1 renewAccessToken")
    assert ask(graph, "Кто проверяет документы?").startswith("service.py:1 dispatch")
    assert ask(graph, "Как открыть список поставщиков?", 64).startswith("orders.py:1 show")
    assert "код" in ask(graph, "Кто проверяет документы?")
    assert ask(graph, "orders.py::show").startswith("orders.py:1 show")
    assert "orders.py" in ask(graph, "Список поставщиков", focus="show")
    assert "Нет совпадений" in ask(graph, "Unrelated puzzling unicorn")


def test_profile_cache_and_changed_source(graph):
    q = "Где открыть архив квитанций?"
    assert ask(graph, q).startswith("vault.py:1 render")
    limited = scoped_graph(graph, {"pins": {"orders.py", "other.py"}})
    assert "vault" not in ask(limited, q)
    assert "render" not in ask(limited, q)
    assert "vault" in ask(graph, q)
    (graph.root / "vault.py").write_text("def render(): pass\n", encoding="utf8")
    assert ask(graph, q) == "Обновите индекс"
    assert "Обновите индекс" in ask(graph, "vault.py::render")


def test_hints_and_stale(graph):
    hints = graph.root / ".projectmap/tasks.json"
    hints.write_text(json.dumps({"сверка": ["orders.py::show", "orders.py::show"]}), encoding="utf8")
    assert ask(graph, "Сверка записей").count("orders.py:1 show") == 1
    (graph.root / "orders.py").unlink()
    assert "Обновите индекс" in ask(graph, "Сверка записей")


def test_class_does_not_inherit_priority_of_method(tmp_path):
    (tmp_path / "store.py").write_text(
        "class Warehouse:\n"
        "    def reserve_stock(self):\n"
        "        return 'reserve stock before checkout'\n", encoding="utf8")
    index = tmp_path / ".projectmap/out/graph.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps(build_graph(tmp_path, history_limit=0)), encoding="utf8")
    g = Graph(tmp_path, index)
    result = ask(g, "How does the warehouse reserve stock before checkout?")
    assert result.splitlines()[0] == "store.py:2 reserve_stock"
    assert ask(g, "Warehouse").startswith("store.py:1 Warehouse")
