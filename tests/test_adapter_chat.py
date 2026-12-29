"""Адаптер чатов: сессии в chat/ — узлы с атрибутами, транскрипт для карточки и связи `discusses` на упомянутые файлы."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from projectmap import grammars
from projectmap.adapter_chat import dump_session, parse_session
from projectmap.build import build_graph
from projectmap.config import Config
from projectmap.view import build_view

ROOT = Path(__file__).resolve().parents[1]

SESSION_JSONL = "\n".join([
    json.dumps({"meta": {"title": "GPU UNLOCK", "model": "bionic-1", "session": "s1"}}, ensure_ascii=False),
    json.dumps({"role": "user", "ts": "2026-12-03T10:00:00Z", "text": "Посмотри baselines/base_gemm.txt и app/main.py"}, ensure_ascii=False),
    json.dumps({"role": "assistant", "ts": "2026-12-03T10:01:00Z", "text": "Готово.", "reasoning": "думаю про GEMM"}, ensure_ascii=False),
]) + "\n"

FILES = {
    "app/main.py": "print('hi')\n",
    "baselines/base_gemm.txt": "FP16 GEMM: 64.1 TFLOPS\n",
    "chat/session1.jsonl": SESSION_JSONL,
    "chat/note.md": "# Заметка\nСмотри `app/main.py`.\n",
}


@pytest.fixture(scope="module")
def graph(tmp_path_factory):
    try:
        status = grammars.ensure(ROOT, ["python"])
    except grammars.GrammarUnavailable as exc:
        pytest.skip(str(exc))
    if "python" not in status.ready:
        pytest.skip("нет грамматики python")
    root = tmp_path_factory.mktemp("chatproj")
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    patch = pytest.MonkeyPatch()
    patch.setenv(grammars.CACHE_ENV, str(grammars.configure(ROOT)))
    try:
        yield build_graph(root, Config())
    finally:
        patch.undo()


def test_parse_session_jsonl_and_plain():
    s = parse_session(SESSION_JSONL)
    assert s["title"] == "GPU UNLOCK" and s["model"] == "bionic-1"
    assert [m["role"] for m in s["messages"]] == ["user", "assistant"]
    assert s["messages"][1]["reasoning"]
    plain = parse_session("# hello\nworld")
    assert len(plain["messages"]) == 1 and plain["messages"][0]["text"].startswith("# hello")
    assert parse_session(dump_session(s))["title"] == "GPU UNLOCK"  # круговой проход


def test_chat_node_attrs(graph):
    node = next(n for n in graph["nodes"] if n["id"] == "file:chat/session1.jsonl")
    assert node["sub"] == "chat"
    assert node["n_msgs"] == 2
    assert node["model"] == "bionic-1"
    assert node["first_ts"].startswith("2026-12-03T10:00")
    assert len(node["chat"]) == 2


def test_discusses_edges(graph):
    edges = {(e["from"], e["to"]) for e in graph["edges"] if e["rel"] == "discusses"}
    assert ("file:chat/session1.jsonl", "file:app/main.py") in edges
    assert ("file:chat/session1.jsonl", "file:baselines/base_gemm.txt") in edges


def test_view_exposes_chat(graph):
    view = build_view(graph)
    node = next(n for n in view["nodes"] if n["path"] == "chat/session1.jsonl")
    assert node["kind"] == "chat" and len(node["chat"]) == 2
    pair = [e for e in view["edges"] if {e["s"], e["t"]} == {"file:chat/session1.jsonl", "file:app/main.py"}]
    assert pair and "discusses" in pair[0]["rels"]
