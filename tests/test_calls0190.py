"""Verified Python import sites across graph, MCP, profile and reading client."""
import json
import pytest

from projectmap.build import build_graph
from projectmap.compact_source import CompactSource
from projectmap.mcp_server import Graph
from projectmap.reading import ReadingClient
from projectmap.release import scoped_graph
from projectmap.task_tools import get_symbol_source
from projectmap.budget import counter


def make(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf8")
    graph = root / ".projectmap" / "out" / "graph.json"
    graph.parent.mkdir(exist_ok=True, parents=True)
    graph.write_text(json.dumps(build_graph(root, history_limit=0)), encoding="utf8")
    return Graph(root, graph)


def source(graph, site="main.py:3", query="send", **options):
    return json.loads(get_symbol_source(graph, dict(at=site, query=query, **options)))


FILES = {
    "main.py": "from shop import post as send\ndef go():\n    return send()\n",
    "shop/__init__.py": "from .public import commit as post\n",
    "shop/public.py": "from .worker import write as commit\n",
    "shop/worker.py": "def write():\n    return 'данные'\n",
    "noise.py": "def send(): pass\n",
}


@pytest.fixture
def graph(tmp_path):
    return make(tmp_path, FILES)


def test_hops_budget_legacy_and_compact(graph):
    row = source(graph, max_tokens=512, with_revision=True)
    assert row["path"] == "shop/worker.py"
    assert row["via"] == ["main.py:1", "shop/__init__.py:1", "shop/public.py:1"]
    assert row["lines"] == [[1, "def write():"], [2, "    return 'данные'"]]
    assert get_symbol_source(graph, dict(query="send")).startswith("noise.py:1-1\n")
    compact = CompactSource(get_symbol_source)
    args = dict(query="send", at="main.py:3", session="one", max_tokens=512)
    first = compact(graph, args)
    assert "main.py:3 -> main.py:1 -> shop/__init__.py:1 -> shop/public.py:1 -> shop/worker.py" in first
    assert "unchanged" in compact(graph, args)
    assert counter(graph.root)(first) <= 512
    assert source(graph, focus="данные", radius=0)["lines"] == [row["lines"][1]]
    with pytest.raises(ValueError):
        source(graph, signature_only=True)


@pytest.mark.parametrize("file", ["main.py", "shop/__init__.py", "shop/public.py", "shop/worker.py"])
def test_stale_after_delivery(graph, file):
    c = ReadingClient(lambda name, **args: (get_symbol_source(graph, args), False), history="live")
    item = c.source("send", at="main.py:3")
    assert item.path == "shop/worker.py" and "shop/public.py:1" in item.text
    assert c.acknowledge(item, item.text)
    assert c.source("send", at="main.py:3").view == "unchanged"
    (graph.root / file).write_text("# changed\n", encoding="utf8")
    with pytest.raises(ValueError, match="Обновите индекс"):
        c.source("send", at="main.py:3")


def test_hidden_bridge_and_repeated_edge(graph):
    assert source(scoped_graph(graph, {"pins": set(FILES)}))["path"] == "shop/worker.py"
    hidden = scoped_graph(graph, {"pins": set(FILES) - {"shop/public.py"}})
    with pytest.raises(ValueError) as err:
        source(hidden)
    assert "shop/public" not in str(err.value)
    assert not [e for e in hidden.data["edges"] if e["rel"] == "calls"]
    assert source(graph)["path"] == "shop/worker.py"
    (graph.root / "shop/public.py").unlink()
    with pytest.raises(ValueError, match="Обновите индекс"):
        source(graph)


def test_multiple_ways_same_edge(tmp_path):
    files = dict(FILES)
    files["main.py"] = ("from shop import post as send\nfrom shop.worker import write as raw\n"
                        "def go():\n    send()\n    return raw(), raw()\n")
    g = make(tmp_path, files)
    edge, = [e for e in g.data["edges"] if e["rel"] == "calls"]
    assert edge["n"] == len(edge["sites"]) == 3
    assert source(g, "main.py:4")["via"][-1] == "shop/public.py:1"
    from projectmap.python_calls import call_occurrences
    occurrences=call_occurrences(files["main.py"],5,"raw")
    assert len(occurrences)==2
    with pytest.raises(ValueError,match="Ambiguous"):
        source(g,"main.py:5","raw")
    for occurrence in occurrences:
        assert source(g,"main.py:5","raw",at_utf16=occurrence["utf16"])["via"]==["main.py:2"]
    limited = scoped_graph(g, {"pins": set(files) - {"shop/public.py"}})
    with pytest.raises(ValueError):
        source(limited, "main.py:4")
    for occurrence in occurrences:
        assert source(limited,"main.py:5","raw",at_utf16=occurrence["utf16"])["via"]==["main.py:2"]
    assert edge["n"] == 3 and edge["line"] == 4


def test_reject_bad_locations(graph):
    for site in ("main.py:0", "../main.py:3", "main.py:4", "main.py:1", "main.py",
                 "main.py:+3", "main.py:3\n", "X:/main.py:3", "noise.py:1"):
        with pytest.raises(ValueError):
            source(graph, site)
    for name in ("write", "send()", "shop.worker.write", "raw", "a[1]"):
        with pytest.raises(ValueError):
            source(graph, query=name)


def test_lexical_scopes_and_conflicts(tmp_path):
    files = {"west.py": "def task(): pass", "east.py": "def task(): pass",
             "noise.py": "def hit(): pass",
             "main.py": """from west import task as hit
def a():
    from east import task as hit
    hit()
def b():
    hit()
def other(hit):
    hit()
def nested():
    def inner(hit):
        hit()
    return inner
def variable():
    hit = supplier()
    hit()
def rebound():
    hit()
    hit = supplier()
def conditional():
    if ok:
        from east import task as hit
    hit()
def comp():
    return [hit() for hit in actions]
def via_lambda():
    return lambda hit: hit()
def multi():
    return hit(), (lambda hit: hit())
def exception():
    try: pass
    except Exception as hit:
        hit()
"""}
    g = make(tmp_path, files)
    assert source(g, "main.py:4", "hit")["path"] == "east.py"
    assert source(g, "main.py:6", "hit")["path"] == "west.py"
    for line in (8, 11, 15, 17, 22, 24, 26, 28, 32):
        with pytest.raises(ValueError):
            source(g, f"main.py:{line}", "hit")
    assert len([e for e in g.data["edges"] if e["rel"] == "calls"]) == 2


def test_competing_providers_and_cycles(tmp_path):
    g = make(tmp_path, {"main.py": """from first import loop
import absent
import both
from dynamic import fn
def demo():
    loop()
    absent.ghost()
    both.fn()
    fn()
""", "first.py": "from second import loop", "second.py": "from first import loop",
        "noise.py": "def loop(): pass\ndef ghost(): pass",
        "both.py": "def fn(): pass", "src/both.py": "def fn(): pass",
        "dynamic.py": "def fn(): pass\nfn = wrap(fn)"})
    assert not [e for e in g.data["edges"] if e["rel"] == "calls" and e["from"].startswith("sym:main.py")]
    for n, name in enumerate(("loop", "absent.ghost", "both.fn", "fn"), 6):
        with pytest.raises(ValueError):
            source(g, f"main.py:{n}", name)


def test_namespace_relative_imports_and_guards(tmp_path):
    g = make(tmp_path, {"lib/main.py": "from . import a as ns\ndef go(): return ns.op()",
        "lib/a.py": "def op(): pass", "lib/b.py": "def op(): pass",
        "pkg/__init__.py": "", "pkg/a.py": "def op(): pass", "pkg/b.py": "def op(): pass",
        "main.py": "import pkg.a\nimport pkg.b\ndef go(): return pkg.a.op(), pkg.b.op()"})
    assert source(g, "lib/main.py:2", "ns.op")["path"] == "lib/a.py"
    for name in ("a", "b"):
        assert source(g, "main.py:3", "pkg."+name+".op")["path"] == "pkg/"+name+".py"
    (tmp_path / "pkg/__init__.py").write_text("a = something\n", encoding="utf8")
    with pytest.raises(ValueError, match="Обновите индекс"):
        source(g, "main.py:3", "pkg.a.op")


def test_failed_client_never_falls_back_to_unrelated_definition(graph):
    def old_server(name, **args):
        args.pop("at")
        return get_symbol_source(graph, args), False
    client = ReadingClient(old_server, history="session")
    with pytest.raises(ValueError, match="call site"):
        client.source("send", at="main.py:3")


def test_local_definition_survives_unrelated_import(tmp_path):
    g = make(tmp_path, {"main.py": """def save(): pass
def primary(): save()
def second():
    from other import save
    save()
def third(callback): callback()
""", "other.py": "def save(): pass\ndef callback(): pass"})
    edges = {(e["from"], e["to"]) for e in g.data["edges"] if e["rel"] == "calls"}
    assert edges == {("sym:main.py::primary", "sym:main.py::save"),
                     ("sym:main.py::second", "sym:other.py::save")}
    assert source(g, "main.py:5", "save")["path"] == "other.py"
    with pytest.raises(ValueError):
        source(g, "main.py:6", "callback")


def test_package_alias_and_builtin_name(tmp_path):
    g = make(tmp_path, {"main.py": """import price as quote
from price import calculate as sum
def first():
    return quote.calculate()
def second():
    return sum()
""", "quote.py": "def calculate(): return 0",
        "price.py": "def calculate(): return 1"})
    assert source(g, "main.py:4", "quote.calculate")["path"] == "price.py"
    assert source(g, "main.py:6", "sum")["path"] == "price.py"


@pytest.mark.parametrize("file", ["main.py", "shop/__init__.py", "shop/public.py", "shop/worker.py"])
def test_stale_edges_in_flow_and_both_directions(graph, file):
    from projectmap.task_tools import context_many, trace_flow
    flow = dict(query="go", target="shop/worker.py::write")
    assert "shop/worker.py" in trace_flow(graph, flow)
    assert "write@shop/worker.py" in context_many(graph, dict(queries=["go"]))
    (graph.root / file).write_text("# changed", encoding="utf8")
    with pytest.raises(ValueError, match="Обновите индекс"):
        trace_flow(graph, flow)
    for q in ["go", "shop/worker.py::write"]:
        result = context_many(graph, dict(queries=[q], max_tokens=384))
        assert "Обновите индекс" in result and file in result
        assert "write@shop/worker.py" not in result and "go@main.py" not in result
