"""Bounds are measured on exact serialized response, not a row approximation."""
import json
from types import SimpleNamespace
import pytest
from projectmap import budget, task_tools, mcp_server


def byte_count(value):
    return len(value.encode("utf8"))


@pytest.mark.parametrize("bound", [128, 129, 130, 131, 160, 255])
def test_overflow_is_complete_typed_json(bound):
    full = ('F:1 visible heading "quote"\n' + "кириллица 🚀\n") * 40 + "STALE SOURCE"
    out = task_tools._context_many_budget(full, bound, byte_count)
    assert byte_count(out) <= bound
    obj = json.loads(out)
    assert obj["view"] == "details_required" and obj["partial"] is True
    assert obj["reason"] == "budget" and obj["unit"] == "bytes"
    assert obj["message"] == "Неполный ответ"
    assert obj.get("required", byte_count(full)) == byte_count(full)
    assert not any(key in obj for key in ("source", "text", "path", "proof", "receipt", "revision"))
    assert "visible heading" not in out and "STALE SOURCE" not in out
    assert obj.get("next", "reduce_queries_or_limit_or_increase_max_tokens") == "reduce_queries_or_limit_or_increase_max_tokens"


def test_exact_fit_and_impossible_minimum():
    full = ('unicode: тест 🚀 "quote"\n') * 8
    for bound in (byte_count(full), byte_count(full)+1):
        assert task_tools._context_many_budget(full, bound, byte_count) == full
    with pytest.raises(ValueError, match="typed refusal"):
        task_tools._context_many_budget(full, 1, byte_count)


def test_context_many_forced_byte_proxy_and_no_writes(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_text("unchanged", encoding="utf8")
    n = {"id": "sym:source.py::f", "path": "source.py", "kind": "symbol",
         "line": 1, "label": "f"}
    g = SimpleNamespace(root=tmp_path, nodes={"file:source.py": {}})
    monkeypatch.setattr(task_tools, "resolve", lambda *_: n)
    monkeypatch.setattr(task_tools, "_links", lambda *_: "данные 🚀" * 50)
    monkeypatch.setattr(mcp_server, "tool_impact", lambda *_: "impact")
    monkeypatch.setattr(budget, "counter", lambda _: byte_count)
    args = {"queries": ["f"]}
    before = {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    full = task_tools.context_many(g, args)
    assert task_tools.context_many(g, dict(args, max_tokens=byte_count(full))) == full
    assert task_tools.context_many(g, dict(args, max_tokens=8192)) == full
    small = task_tools.context_many(g, dict(args, max_tokens=128))
    assert byte_count(small) <= 128 and json.loads(small)["view"] == "details_required"
    for invalid in [0, True, 127, 8193]:
        with pytest.raises(ValueError):
            task_tools.context_many(g, dict(args, max_tokens=invalid))
    assert before == {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
