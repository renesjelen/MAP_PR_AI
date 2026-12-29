"""Адаптер чатов: сессии в каталоге `chat/` становятся узлами графа и связями с обсуждаемыми файлами.

Сессия — файл в `chat/` проекта: JSONL (первая строка — метаданные `{"meta": {...}}`, дальше сообщения
`{"role", "ts", "text", "reasoning"}`) или Markdown/обычный текст (весь файл — одно сообщение). Адаптер добавляет
атрибуты узла чат-файла (число сообщений, период, модель), полный транскрипт для карточки просмотрщика
(с ограничением размера на сессию) и связи `discusses` от сессии к файлам проекта, упомянутым в тексте.
Импорт транскриптов — командой `projectmap chat add`.
"""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any

from projectmap.adapters import Adapter, AdapterContext
from projectmap.graphbuf import file_id

CHAT_DIR = "chat"  # каталог сессий относительно корня проекта
MAX_TRANSCRIPT_BYTES = 200_000  # потолок транскрипта одной сессии в данных узла (карточка просмотрщика)
PATH_TOKEN = re.compile(r"(?<![\w./\-])((?:[A-Za-z0-9_.\-]+/)+[A-Za-z0-9_.\-]+\.[A-Za-z0-9]{1,8})")


def parse_session(text: str, *, title: str = "", model: str = "") -> dict[str, Any]:
    """Разобрать сессию: JSONL (мета + сообщения) или обычный текст (одно сообщение)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    messages: list[dict[str, str]] = []
    meta: dict[str, str] = {}
    jsonl = False
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            break
        if not isinstance(obj, dict):
            break
        if "meta" in obj and not messages:
            meta = {k: str(v) for k, v in (obj["meta"] or {}).items() if isinstance(v, (str, int))}
            continue
        msg = {"role": str(obj.get("role") or "user"), "ts": str(obj.get("ts") or ""), "text": str(obj.get("text") or "")}
        if obj.get("reasoning"):
            msg["reasoning"] = str(obj["reasoning"])
        messages.append(msg)
    else:
        jsonl = bool(lines)
    if not jsonl:  # не JSONL (или пустой): весь текст — одно сообщение
        return {"title": title, "model": model, "session": "", "messages": [{"role": "user", "ts": "", "text": text.strip()}]}
    return {
        "title": meta.get("title") or title,
        "model": meta.get("model") or model,
        "session": meta.get("session") or "",
        "messages": messages,
    }


def dump_session(session: dict[str, Any]) -> str:
    """Канонический JSONL сессии: строка метаданных + по строке на сообщение."""
    lines = [json.dumps({"meta": {k: session[k] for k in ("title", "model", "session") if session.get(k)}}, ensure_ascii=False)]
    lines += [json.dumps(m, ensure_ascii=False) for m in session["messages"]]
    return "\n".join(lines) + "\n"


def _fit(messages: list[dict[str, str]], limit: int = MAX_TRANSCRIPT_BYTES) -> list[dict[str, str]]:
    """Сообщения в пределах лимита байт (чтобы транскрипт не раздувал данные просмотрщика)."""
    out: list[dict[str, str]] = []
    size = 0
    for msg in messages:
        b = len(json.dumps(msg, ensure_ascii=False).encode("utf-8"))
        if out and size + b > limit:
            break
        out.append(msg)
        size += b
    return out


def _applies(ctx: AdapterContext) -> bool:
    return any(p.startswith(CHAT_DIR + "/") for p in ctx.facts)


def _run(ctx: AdapterContext) -> None:
    files = set(ctx.facts)
    sessions = discussed = 0
    for path in sorted(p for p in ctx.facts if p.startswith(CHAT_DIR + "/")):
        text = ctx.text(path)
        if not text:
            continue
        session = parse_session(text, title=path.rsplit("/", 1)[-1])
        messages = session["messages"]
        sessions += 1
        stamps = [m["ts"] for m in messages if m["ts"]]
        first_user = next((m["text"] for m in messages if m["role"] == "user" and m["text"]), "")
        ctx.add_node(file_id(path), "file", path.rsplit("/", 1)[-1], path=path, sub="chat",
                     doc=first_user[:200] or session["title"], title=session["title"], model=session["model"],
                     n_msgs=len(messages), first_ts=min(stamps) if stamps else "", last_ts=max(stamps) if stamps else "",
                     chat=_fit(messages))
        for token in PATH_TOKEN.findall(text):
            target = posixpath.normpath(token)
            hit = target if target in files else (token if token in files else "")
            if hit:
                ctx.edges.add(file_id(path), file_id(hit), "discusses")
                discussed += 1
    ctx.notes.append(f"чаты: сессий {sessions}, упоминаний файлов {discussed}")


ADAPTER = Adapter("chat", "Чат-сессии и их связи с файлами проекта", _applies, _run)
