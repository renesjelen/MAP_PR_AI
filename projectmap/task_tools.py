"""Read-only task retrieval over projectmap graphs. No executable expressions."""
from __future__ import annotations

import hashlib
import re
from collections import deque
from pathlib import Path
import json

from projectmap.graphbuf import read_text
from projectmap import source_window
from projectmap.context import SKIP_DIRS, tracked_files
from projectmap.config import load_config

Q = {"type": "string", "minLength": 1}
INT = {"type": "integer", "minimum": 0}
BATCH = {"type": "array", "items": Q, "minItems": 1, "maxItems": 16}
TOOLS = [
    ("context_many", "Пакет имён или путей. ? = связь по имени. Влияние один раз на файл.",
     {"queries": BATCH, "focus": Q, "offset": INT, "limit": INT,
      "max_tokens":{"type":"integer","minimum":128,"maximum":8192}}),
    ("get_symbol_source", "Проверенный код символа. Для Python-импорта at=файл.py:строка вызова, query как в коде без скобок. max_tokens — выборка, focus — буквальный текст, radius — соседи. with_revision — JSON для клиента без session. Для повтора с сохранённым ответом передайте session и since=receipt.", {"query": Q, "at": Q, "signature_only": {"type": "boolean"}, **source_window.OPTIONS}),
    ("trace_flow", "Кратчайший путь вызовов от query до target.", {"query": Q, "target": Q, "depth": INT}),
    ("detect_changes", "Изменения относительно индекса и их влияние. До переиндексации.", {}),
    ("task_context", "Текст задачи или имена. Бюджет o200k_base, без токенизатора консервативно по байтам.",
     {"query": Q, "max_tokens": {"type": "integer", "minimum": 64, "maximum": 8192}, "focus": Q}),
]
REQUIRED = {"context_many": ["queries"], "trace_flow": ["query", "target"]}
CALLS = {"calls", "calls_ref"}


def _key(node):
    return node["id"].split(":", 1)[1]


def resolve(g, query):
    q = query.strip().replace("\\", "/")
    if not q:
        raise ValueError("Пустой запрос")
    hits = [n for n in g.nodes.values() if n["kind"] in ("file", "symbol")
            and q in (n["label"], _key(n))]
    if not hits:
        hits = [n for n in g.nodes.values() if n['kind']=='symbol' and n.get('lang')=='bsl'
                and q.casefold() in (n['label'].casefold(),_key(n).casefold())]
    if not hits and '::' not in q and '.' in q:
        hits = [n for n in g.nodes.values() if n['kind'] == 'symbol'
                and _key(n).partition('::')[2] == q]
    if not hits and '::' in q:
        path, symbol = q.split('::', 1)
        hits = [n for n in g.nodes.values() if n['kind'] == 'symbol'
                and n['path'] == path and n['label'] == symbol]
    if len(hits) == 1:
        return hits[0]
    options = hits or g.find(q, ("file", "symbol"), 6)
    raise ValueError("Уточните " + q + ": " + (", ".join(_key(n) for n in options[:8]) or "нет в индексе"))


def _text(g, path):
    from .config import private
    if private(path):
        return None
    root = g.root.resolve()
    if hasattr(g, 'profile_paths') and path not in g.profile_paths:
        return None
    name = Path(path)
    if name.is_absolute() or name.drive or ".." in name.parts or ":" in path:
        raise ValueError("Недопустимый путь")
    full = (root / name).resolve()
    if full != root / name or not full.is_relative_to(root) or not full.is_file():
        return None
    return read_text(root, path)


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest() if text is not None else None


def _checked(g, path):
    text = _text(g, path)
    expected = g.nodes["file:" + path].get("text_sha256")
    if not expected or digest(text) != expected:
        raise ValueError("Обновите индекс: " + path)
    return text


def _at_call(g, at, query):
    """Select an indexed import site without doing a global name search."""
    if not isinstance(at, str) or not re.fullmatch(r"[^:\r\n]+\.py:[1-9][0-9]{0,8}", at):
        raise ValueError("Укажите at в формате путь.py:номер строки вызова")
    if not isinstance(query, str) or not all(n.isidentifier() for n in query.split(".")):
        raise ValueError("Укажите написание вызова без скобок")
    path, _, line = at.replace("\\", "/").rpartition(":")
    root = "file:" + path
    if root not in g.nodes:
        raise ValueError("Файл вызова отсутствует в области поиска")
    _checked(g, path)
    owners = [root] + [e["to"] for e in g.out.get(root, ()) if e["rel"] == "defines"]
    matches = {}
    for owner in owners:
        for edge in g.out.get(owner, ()):
            if edge["rel"] not in ("calls", "covers"):
                continue
            for number, name, via, guards in edge.get("sites", ()):
                if number == int(line) and name == query:
                    matches[edge["to"]] = (via, guards)
    if len(matches) != 1:
        raise ValueError("Нет однозначного перехода по явному импорту Python. Проверьте строку и индекс 0.19.0+.")
    key, (via, guards) = next(iter(matches.items()))
    for dep in {p for p, _ in via}.union(guards) - {path}:
        if "file:" + dep not in g.nodes:
            raise ValueError("Переход недоступен в области поиска")
        _checked(g, dep)
    return g.nodes[key], [f"{p}:{n}" for p, n in via]


def get_symbol_source(g, args):
    via = None
    if "at" in args:
        node, via = _at_call(g, args["at"], args["query"])
    else:
        node = resolve(g, args["query"])
    if node["kind"] != "symbol":
        raise ValueError("Укажите символ")
    text = _checked(g, node["path"])
    window = via is not None or not source_window.OPTIONS.keys().isdisjoint(args)
    if args.get("signature_only"):
        if window:
            raise ValueError("signature_only несовместим с выборкой")
        return node.get("sig") or g.label(node["id"])
    if node.get("span"):
        start, end = node["span"]
        data = text.encode("utf8")
        if not 0 <= start < end <= len(data):
            raise ValueError("Ошибка диапазона")
        body = data[start:end].decode("utf8")
        if window:
            first = data.count(b"\n", 0, start) + 1
    elif node.get("end_line") and node.get("lang") == "py":
        first = node["line"]
        body = "\n".join(text.split("\n")[first-1:node["end_line"]])
    else:
        raise ValueError("Нет проверенного диапазона, используйте signature_only")
    if window:
        return source_window.excerpt(g, node, args, body, first, document=text, via=via)
    if len(body) > 32000:
        raise ValueError("Слишком большой символ, используйте signature_only")
    return f"{node['path']}:{node['line']}-{node['end_line']}\n{body}"


def _check_import_edge(g, edge, checked):
    """Do not show a stale call even when both endpoint files are unchanged."""
    if not edge.get("sites"):
        return
    paths = {g.nodes[edge[end]]["path"] for end in ("from", "to")}
    for _, _, via, guards in edge["sites"]:
        paths.update(p for p, _ in via)
        paths.update(guards)
    for path in sorted(paths - checked):
        _checked(g, path)
        checked.add(path)


def _links(g, node, incoming, focus, offset, limit, checked):
    edges = (g.inc if incoming else g.out).get(node["id"], [])
    rows, selected = [], []
    for edge in edges:
        if edge["rel"] not in CALLS | {"calls_api", "handles", "handled_by"}:
            continue
        peer = g.nodes[edge["from" if incoming else "to"]]
        mark = "?" if edge.get("how") in ("unique", "url_only") else ""
        line = edge.get("line") if incoming else peer.get("line")
        path = peer["path"] if peer["path"] != node["path"] else ""
        row = f"{peer['label']}{mark}@{path}:{line or '-'}"
        selected.append(edge)
        rows.append((peer["label"].lower() != focus, focus not in _key(peer).lower(), len(rows), row))
    # Validate just the visible rows, once per source file in the batch.
    values = {}
    for _, _, index, row in sorted(rows):
        values.setdefault(row, selected[index])
    page = []
    for row, edge in list(values.items())[offset:offset+limit]:
        try:
            _check_import_edge(g, edge, checked)
        except ValueError as exc:
            row = str(exc)
        page.append(row)
    if offset + limit < len(values):
        page.append(f"… {offset+limit}/{len(values)}")
    return ", ".join(page) or "—"


def context_many(g, args):
    from projectmap.mcp_server import tool_impact
    queries = args["queries"]
    if not isinstance(queries, list) or not 1 <= len(queries) <= 16:
        raise ValueError("Ожидается список из 1–16 имён")
    focus = args.get("focus", "").lower()
    offset = max(0, int(args.get("offset", 0)))
    limit = min(50, max(1, int(args.get("limit", 5))))
    rows, paths, seen, checked = [], {}, set(), set()
    for q in queries:
        try:
            n = resolve(g, q)
        except ValueError as exc:
            rows.append(str(exc))
            continue
        if n["id"] in seen:
            continue
        seen.add(n["id"])
        path = n["path"]
        if path not in paths:
            paths[path] = tool_impact(g, {"query": path})
            if g.nodes["file:" + path].get("text_sha256"):
                try:
                    _checked(g, path)
                    checked.add(path)
                except ValueError as exc:
                    rows.append(str(exc))
        if n["kind"] == "file":
            defs = [g.nodes[e["to"]]["label"] for e in g.out.get(n["id"], []) if e["rel"] == "defines"]
            rows.append(f"{path} ({len(defs)}): " + ", ".join(defs[offset:offset+limit]))
        else:
            rows.append(f"{path}:{n['line']} {n['label']}")
            for incoming, arrow in [(True, "←"), (False, "→")]:
                rows.append(arrow + " " + _links(g, n, incoming, focus, offset, limit, checked))
    full="\n".join([*rows, *paths.values()])
    if 'max_tokens' not in args:return full
    from projectmap.budget import counter
    budget=args['max_tokens']
    if type(budget) is not int or not 128<=budget<=8192:
        raise ValueError('max_tokens должен быть от 128 до 8192')
    count=counter(g.root)
    if count(full)<=budget:return full
    note='… Неполный ответ. Сверьте исходники. Уточните путь или увеличьте max_tokens.'
    # Preserve association between each arrow and its heading. Never clip a path.
    partial=[]
    for row in full.splitlines():
        if count('\n'.join([*partial,row,note]))>budget:break
        partial.append(row)
    return '\n'.join([*partial,note])


def trace_flow(g, args):
    src, dst = (resolve(g, args[key]) for key in ("query", "target"))
    depth = min(16, max(1, int(args.get("depth", 8))))
    queue = deque([(src["id"], [])])
    seen = {src["id"]}
    while queue:
        key, chain = queue.popleft()
        if key == dst["id"]:
            checked = {src["path"], *(g.nodes[e["to"]]["path"] for e in chain)}
            for path in checked:
                if g.nodes["file:" + path].get("text_sha256"):
                    _checked(g, path)
            rows = [g.label(src["id"])]
            for edge in chain:
                _check_import_edge(g, edge, checked)
                caller = g.nodes[edge["from"]]
                mark = "?" if edge.get("how") in ("unique", "url_only") else ""
                rows.append(f"{caller['path']}:{edge.get('line')} →{mark} " + g.label(edge["to"]))
            return "\n".join(rows)
        if len(chain) < depth:
            for edge in g.out.get(key, []):
                if edge["rel"] in CALLS | {"calls_api", "handles", "handled_by"} and edge["to"] not in seen:
                    seen.add(edge["to"])
                    queue.append((edge["to"], chain + [edge]))
    return f"В графе нет пути до глубины {depth}. Проверьте динамические действия."


def detect_changes(g, args):
    from projectmap.mcp_server import tool_impact
    if g.data.get('source', {}).get('version'):
        from .freshness import differences
        groups = differences(g.root, g.data, load_config(g.root))
        lines = []
        for key, prefix in [('added','+'),('removed','-'),('modified','~'),('unverified','?'),('configuration','config')]:
            for path in groups[key]:
                lines.append(prefix + ' ' + path)
                if key in ('modified','removed'):
                    lines.append(tool_impact(g, {'query':path}))
        return '\n'.join(lines) or 'Изменений относительно индекса нет'
    from subprocess import check_output, DEVNULL, CalledProcessError
    config = load_config(g.root)
    try:
        raw = check_output(["git", "-C", str(g.root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"], stderr=DEVNULL)
        paths = raw.decode("utf8").split("\0")
    except (OSError, CalledProcessError):
        paths = tracked_files(g.root)
    current = {p for p in paths if p and not config.is_ignored(p) and (g.root / p).is_file()
               and ("file:" + p in g.nodes or not SKIP_DIRS.intersection(Path(p).parts[:-1]))}
    files = {n["path"]: n for n in g.nodes.values() if n["kind"] == "file"}
    current = {p for p in current if not p.startswith((".projectmap/out/", ".projectmap/grammars/"))}
    files = {p: n for p, n in files.items() if not p.startswith((".projectmap/out/", ".projectmap/grammars/"))}
    lines = []
    for path in sorted(current | files.keys()):
        if path not in files:
            lines.append("+ " + path)
            continue
        if path not in current:
            status = "-"
        elif files[path].get("text_sha256"):
            if digest(_text(g, path)) == files[path]["text_sha256"]:
                continue
            status = "~"
        elif (g.root / path).stat().st_mtime <= g.data["built_at"]:
            continue
        else:
            status = "~mtime"
        lines.append(status + " " + path + "\n" + tool_impact(g, {"query": path}))
    return "\n".join(lines) or "Изменений относительно индекса нет"


def task_context(g, args):
    from projectmap.budget import counter
    budget = min(8192, max(64, int(args.get("max_tokens", 500))))
    count = counter(g.root)
    query = args["query"].strip()
    focus = args.get("focus", "")
    words = re.findall(r"[\w$]+", query.lower())
    if not words:
        raise ValueError("Укажите задачу")
    ranked = []
    for n in g.nodes.values():
        if n["kind"] not in ("file", "symbol"):
            continue
        name = n["label"].lower()
        exact = _key(n).lower() == query.lower() or name == query.lower()
        score = 100 * exact + 20 * (name in words)
        hay = " ".join([_key(n), n.get("doc", ""), *n.get("keywords", [])]).lower()
        score += sum(1 for w in set(words) if len(w) >= 3 and w in hay)
        if score:
            ranked.append((-score, _key(n)))
    # Optional project vocabulary maps human terms to qualified entry points.
    hints = _text(g, ".projectmap/tasks.json")
    if hints:
        for terms, targets in json.loads(hints).items():
            if all(any(w.startswith(term) for w in words) for term in terms.lower().split()):
                ranked.extend((-50, name) for name in targets)
    if not ranked:
        return "Нет совпадений. Уточните имя."
    queries = list(dict.fromkeys(q for _, q in sorted(ranked)))[:5]
    rows = context_many(g, {"queries": queries, "focus": focus, "limit": 5}).splitlines()
    if len(set(q for _, q in ranked)) > len(queries):
        rows.append("… показаны первые 5 совпадений")
    rows.sort(key=lambda r: not r.startswith("Обновите индекс"))
    output = []
    suffix = "… есть ещё"
    for row in rows:
        if count("\n".join(output + [row, suffix])) > budget:
            if row.startswith("Обновите индекс"):
                return "Обновите индекс"
            return "\n".join(output + [suffix])
        output.append(row)
    return "\n".join(output)


HANDLERS = {fn.__name__: fn for fn in (context_many, get_symbol_source, trace_flow, detect_changes, task_context)}
