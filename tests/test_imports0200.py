"""Conservative imports inside function-local conditions."""
import json
import pytest

from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.task_tools import get_symbol_source


def example(root, body, extra=None):
    files = {"app.py": body, "dest.py": "def post(): pass\n",
             "noise.py": "def run(): pass\n", **(extra or {})}
    for path, text in files.items():
        (root / path).write_text(text, encoding="utf8")
    index = root / ".projectmap/out/graph.json"
    index.parent.mkdir(parents=True)
    index.write_text(json.dumps(build_graph(root, history_limit=0)), encoding="utf8")
    return Graph(root, index)


def at(g, line, name="run"):
    return json.loads(get_symbol_source(g, dict(at=f"app.py:{line}", query=name, max_tokens=512)))


def test_same_arm_nested_and_return(tmp_path):
    g = example(tmp_path, """def go(ok, fast):
    if ok:
        from dest import post as run
        if fast:
            return run()
        return run()
    else:
        return run()
    run()
""")
    for line in (5, 6):
        result = at(g, line)
        assert result["path"] == "dest.py" and result["via"] == ["app.py:3"]
    for line in (8, 9):
        with pytest.raises(ValueError, match="Нет однозначного перехода"):
            at(g, line)
    with pytest.raises(ValueError):
        at(scoped_graph(g, {"pins": {"app.py", "noise.py"}}), 5)
    (tmp_path / "dest.py").write_text("def post(): return 1\n", encoding="utf8")
    with pytest.raises(ValueError, match="Обновите индекс"):
        at(g, 6)


def test_else_and_qualified(tmp_path):
    g = example(tmp_path, """def pick(ok):
    if ok:
        return
    else:
        import dest as api
        return api.post()
""")
    assert at(g, 6, "api.post")["path"] == "dest.py"


@pytest.mark.parametrize("body,line", [
    ("def go(x):\n    if x:\n        from dest import post as run\n    return run()", 4),
    ("def go(run):\n    if run:\n        from dest import post as run\n        run()", 4),
    ("def go(x):\n    if x:\n        from dest import post as run\n        run = x\n        run()", 5),
    ("def go(x):\n    if x:\n        run()\n        from dest import post as run", 3),
    ("def go(x):\n    if x:\n        try:\n            from dest import post as run\n"
     "        except ImportError:\n            pass\n        run()", 7),
    ("def go(x):\n    if x:\n        from dest import post as run\n        def inner():\n            run()", 5),
    ("def go(x):\n    if x:\n        if x > 2:\n            from dest import post as run\n        run()", 5),
    ("def go(x):\n    if x:\n        from dest import post as run\n        run()\n"
     "    else:\n        from noise import run", 4),
])
def test_no_guesses(tmp_path, body, line):
    with pytest.raises(ValueError, match="Нет однозначного перехода"):
        at(example(tmp_path, body + "\n"), line)


def test_import_cycle(tmp_path):
    g = example(tmp_path, "def go(x):\n    if x:\n        from a import run\n        run()\n",
                {"a.py": "from b import run\n", "b.py": "from a import run\n"})
    with pytest.raises(ValueError, match="Нет однозначного перехода"):
        at(g, 4)
