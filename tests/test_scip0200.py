"""Binary SCIP navigation and independent source, scope and conflict checks."""
import json
from types import SimpleNamespace
import pytest

from projectmap import scip
from projectmap.build import build_graph
from projectmap.compact_source import CompactSource
from projectmap.budget import counter
from projectmap.mcp_server import Graph
from projectmap.reading import ReadingClient
from projectmap.release import scoped_graph
from projectmap.scip_wire import Index
from projectmap.task_tools import get_symbol_source

FILES = {"app.py": "from left import save\ndef go(x):\n    z = 'тест 🚀'; return x.run()\n    save()\n",
         "left.py": "class A:\n    def run(self): return 1\n\ndef save(): return 1\n",
         "right.py": "class B:\n    def run(self): return 2\n\ndef save(): return 2\n"}


def emit(doc, token, line, col, width, role=0, typed=0):
    occ = doc.occurrences.add(symbol=token, symbol_roles=role)
    if typed == 1:
        occ.range.extend([0, 0, 0])
        occ.single_line_range.line = line
        occ.single_line_range.start_character = col
        occ.single_line_range.end_character = col + width
    elif typed == 2:
        r = occ.multi_line_range
        r.start_line = r.end_line = line
        r.start_character, r.end_character = col, col + width
    else:
        occ.range.extend([line, col, col + width])


def example(tmp_path, enc=2, typed=0):
    idx = Index()
    idx.metadata.project_root = tmp_path.as_uri()
    idx.metadata.tool_info.name = "fixture"
    idx.metadata.tool_info.version = "1.0"
    for path, body in FILES.items():
        (tmp_path / path).write_text(body, encoding="utf8")
        doc = idx.documents.add(relative_path=path, text=body, position_encoding=enc)
        if path == "app.py":
            prefix = body.splitlines()[2].partition("run")[0]
            x = len(prefix.encode(scip.ENCODINGS[enc])) // (1 << (enc - 1))
            emit(doc, "left-run", 2, x, 3, 8, typed)
            emit(doc, "left-save", 3, 4, 4, 8, typed)
        else:
            emit(doc, path[:-3] + "-run", 1, 8, 3, 1, typed)
            emit(doc, path[:-3] + "-save", 3, 4, 4, 1, typed)
    p = tmp_path / ".projectmap/out/graph.json"
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(build_graph(tmp_path, history_limit=0)), encoding="utf8")
    return Graph(tmp_path, p), idx


def activate(g, idx):
    path = g.root / ".projectmap/out/check.scip"
    path.write_bytes(idx if isinstance(idx, bytes) else idx.SerializeToString())
    return scip.command(g.root, SimpleNamespace(attach=path, detach=False, snapshot=False, status=False))


def lookup(g, direct=False):
    return json.loads(get_symbol_source(g, dict(at="app.py:4" if direct else "app.py:3",
                                              query="save" if direct else "x.run", max_tokens=1024)))


@pytest.mark.parametrize("encoding,typed", [(1, 0), (2, 0), (3, 0), (1, 1), (2, 2)])
def test_coordinates(tmp_path, encoding, typed):
    g, idx = example(tmp_path, encoding, typed)
    with pytest.raises(ValueError, match="Нет однозначного"):
        lookup(g)
    assert lookup(g, True)["path"] == "left.py"
    info = activate(g, idx)
    assert info["links"] == 2
    data = lookup(g)
    # SCIP declares a target; an unknown receiver is not independently bound.
    proof = data["declaration"]
    assert data["view"] == "advisory" and data["status"] == "unproven"
    assert "path" not in data and "via" not in data and "span" not in data
    assert data["declaration_request"]["query"] == "left.py::A.run"
    assert proof["status"] == "advisory" and proof["definition"] == [1, 8, 11]
    assert proof["utf16"] == [2, 28, 31]
    assert proof["revision"] == info["revision"] and proof["index"] == info["index"]
    assert lookup(g, True)["scip"]["status"] == "confirmed"
    assert lookup(g, True)["via"] == ["app.py:1"]


def test_conflicts_and_duplicate_targets(tmp_path):
    g, idx = example(tmp_path)
    idx.documents[0].occurrences[1].symbol = "right-save"
    activate(g, idx)
    with pytest.raises(ValueError, match="Конфликт SCIP"):
        lookup(g, True)
    idx.documents[2].occurrences[0].symbol = "left-run"
    activate(g, idx)
    with pytest.raises(ValueError, match="Нет однозначного"):
        lookup(g)


@pytest.mark.parametrize("error", ["bytes", "other-root", "escape", "stale", "range", "encoding", "missing", "duplicate"])
def test_failed_import_is_atomic(tmp_path, error):
    g, idx = example(tmp_path)
    first = activate(g, idx)
    doc = idx.documents[0]
    if error == "bytes":
        idx = b"\xff"
    elif error == "other-root":
        idx.metadata.project_root = tmp_path.parent.as_uri()
    elif error == "escape":
        doc.relative_path = "../app.py"
    elif error == "stale":
        doc.text += "# changed"
    elif error == "range":
        doc.occurrences[0].range[2] = 99999
    elif error == "encoding":
        doc.position_encoding = 0
    elif error == "missing":
        doc.text = ""
    elif error == "duplicate":
        idx.documents.add().CopyFrom(doc)
    with pytest.raises(ValueError):
        activate(g, idx)
    data = lookup(g)
    assert data["status"] == "unproven" and "path" not in data
    assert data["declaration"]["index"] == first["index"]


@pytest.mark.parametrize("mutation", ["file", "new", "corrupt", "revision"])
def test_invalidate_and_keep_independent_import(tmp_path, mutation, monkeypatch):
    g, idx = example(tmp_path)
    activate(g, idx)
    data = lookup(g)
    assert data["status"] == "unproven" and data["declaration_request"]["query"] == "left.py::A.run"
    if mutation == "file":
        (tmp_path / "right.py").write_text("pass", encoding="utf8")
    elif mutation == "new":
        (tmp_path / "other.py").write_text("pass", encoding="utf8")
    elif mutation == "corrupt":
        (tmp_path / scip.STORE).write_bytes(b"broken")
    else:
        monkeypatch.setattr(scip, "revision", lambda root: "f" * 40)
    if mutation in ("file", "new"):
        # A stale complete source snapshot must fail closed even for native imports.
        for direct in (False, True):
            with pytest.raises(ValueError, match="Обновите индекс"):
                lookup(g, direct)
    else:
        with pytest.raises(ValueError, match="SCIP недоступен"):
            lookup(g)
        assert lookup(g, True)["scip"]["status"] == "ignored"


def test_scope_and_repeat(tmp_path):
    g, idx = example(tmp_path)
    activate(g, idx)
    visible = lookup(scoped_graph(g, {"pins": set(FILES)}))
    assert visible["status"] == "unproven" and "path" not in visible
    assert visible["declaration_request"]["query"] == "left.py::A.run"
    hidden = scoped_graph(g, {"pins": set(FILES) - {"left.py"}})
    with pytest.raises(ValueError) as err:
        lookup(hidden)
    assert "left.py" not in str(err.value)
    compact = CompactSource(get_symbol_source)
    args = dict(query="x.run", at="app.py:3", session="one", max_tokens=1024)
    first = json.loads(compact(g, args))
    assert first["status"] == "unproven" and "path" not in first
    # Advice is not a source receipt and must never be compressed into an unchanged source receipt.
    assert json.loads(compact(g, args)) == first
    client = ReadingClient(lambda name, **args: (get_symbol_source(g, args), False), history="live")
    assert json.loads(client.source("x.run", at="app.py:3", max_tokens=1024).text)["status"] == "unproven"
    args["max_tokens"] = 384
    assert counter(g.root)(compact(g, args)) <= 384
    scip.command(g.root, SimpleNamespace(detach=True))
    with pytest.raises(ValueError):
        compact(g, args)
    assert "scip" not in lookup(g, True)


def test_scip_polymorphism_beats_single_static_definition(tmp_path):
    g, idx = example(tmp_path)
    child = idx.documents[2].symbols.add(symbol="right-run")
    child.relationships.add(symbol="left-run", is_implementation=True)
    info = activate(g, idx)
    assert info["overridden"] == 1
    with pytest.raises(ValueError, match="переопределение"):
        lookup(g)
    assert lookup(g, True)["scip"]["status"] == "confirmed"


def test_graph_blocks_overrides_if_producer_skips_relationship(tmp_path):
    g, idx = example(tmp_path)
    body = "from left import A\nclass B(A):\n    def run(self): return 2\n\ndef save(): return 2\n"
    (tmp_path / "right.py").write_text(body, encoding="utf8")
    idx.documents[2].text = body
    for occ in idx.documents[2].occurrences:
        occ.range[0] += 1
    g.path.write_text(json.dumps(build_graph(tmp_path, history_limit=0)), encoding="utf8")
    g = Graph(tmp_path, g.path)
    assert activate(g, idx)["overridden"] == 1
    with pytest.raises(ValueError, match="переопределение"):
        lookup(g)


def test_wrong_column_never_matched_by_name(tmp_path):
    g, idx = example(tmp_path)
    idx.documents[0].occurrences[0].range[1] -= 1
    assert activate(g, idx)["links"] == 1
    with pytest.raises(ValueError, match="Нет однозначного"):
        lookup(g)


def test_resolve_local_scoped_to_one_document(tmp_path):
    g, idx = example(tmp_path)
    idx.documents[0].occurrences[0].symbol = "local 1"
    idx.documents[1].occurrences[0].symbol = "local 1"
    assert activate(g, idx)["links"] == 1
    with pytest.raises(ValueError, match="Нет однозначного"):
        lookup(g)
