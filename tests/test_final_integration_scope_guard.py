"""Final integration guard checks; NOT RUN in source-only phase."""
import pytest
from projectmap import scope
from projectmap.structured_report import structured_report


def test_independent_read_scope_mutation_blocks_result(monkeypatch, tmp_path):
    states = iter([("cfg", None), ("cfg", None), ("cfg", "new")])
    monkeypatch.setattr(scope, "_public_stamp", lambda root: next(states))
    monkeypatch.setattr(scope, "check_tool", lambda *args: None)
    invoked = []
    def handler():
        invoked.append(True)
        return "old-scope canary"
    with pytest.raises(ValueError, match="Access scope invalid or changed") as exc:
        scope.guard_call(tmp_path, "independent", {}, handler, handler)
    assert invoked == [True]
    assert "canary" not in str(exc.value)


def test_scope_mutation_suppresses_handler_error(monkeypatch, tmp_path):
    states = iter([("cfg", None), ("cfg", None), ("changed", None)])
    monkeypatch.setattr(scope, "_public_stamp", lambda root: next(states))
    monkeypatch.setattr(scope, "check_tool", lambda *args: None)
    def handler():
        raise ValueError("private canary")
    with pytest.raises(ValueError, match="Access scope invalid or changed") as exc:
        scope.guard_call(tmp_path, "independent", {}, handler, handler)
    assert "canary" not in str(exc.value)


@pytest.mark.parametrize("args", [{}, {"profile": "active"}])
def test_structured_direct_denied_active(monkeypatch, tmp_path, args):
    from types import SimpleNamespace
    from projectmap import config
    auth = scope.Authority("active", "digest", {})
    monkeypatch.setattr(config, "load_config_public", lambda root: None)
    monkeypatch.setattr(scope, "authority", lambda root, cfg=None: auth)
    g = SimpleNamespace(root=tmp_path)
    with pytest.raises(ValueError, match="no active-scope evidence proof"):
        structured_report(g, args)
