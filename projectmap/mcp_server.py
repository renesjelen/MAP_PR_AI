"""MCP-сервер карты для ИИ-агентов (stdio, только чтение): поиск и связи по графу проекта с точечным чтением проверенных символов.

Запуск: `projectmap mcp` (в каталоге проекта или с `--root`). Граф берётся из конфига; если его нет, строится при первом запросе.
Каталог инструментов выдаётся через tools/list. Протокол — JSON-RPC по строкам stdin/stdout,
без внешних библиотек.
"""

from __future__ import annotations

import json
import re
import sys
from collections import deque
from pathlib import Path
from typing import Any

from projectmap import __version__, task_tools

PROTOCOL = "2026-07-28"
SERVER_NAME = "projectmap"
SEARCH_KINDS = ("file", "symbol", "route", "table", "env", "service", "ui", "manifest")
CALL_RELATIONS = frozenset({"calls", "calls_ref"})
IMPACT_RELATIONS = frozenset({"calls", "calls_ref", "imports", "depends_on", "inherits", "runs", "renders", "calls_api", "handles", "handled_by"})

TOOLS: list[tuple[str, str, dict[str, Any]]] = [
    ("search", "Найти по имени, пути или ключевому слову: файлы, функции, роуты, таблицы, переменные окружения, элементы интерфейса.",
     {"query": {"type": "string"}, "kind": {"type": "string", "description": "file, symbol, route, table, env, service или ui; пусто — любой"},
      "limit": {"type": "integer", "default": 15}}),
    ("symbol", "Где определена функция, метод или класс (по имени или полному имени): файл:строка, сигнатура, описание, число вызовов.",
     {"query": {"type": "string"}}),
    ("file", "Карточка файла: подсистема, метрики (fan-in/out, нестабильность, правки), определения, соседи, роуты, таблицы, тесты.",
     {"query": {"type": "string", "description": "путь или его конец, например services/queue.py"}}),
    ("callers", "Кто вызывает функцию.", {"query": {"type": "string"}, "limit": {"type": "integer", "default": 20}}),
    ("callees", "Что вызывает функция и где это определено.", {"query": {"type": "string"}, "limit": {"type": "integer", "default": 20}}),
    ("neighbors", "Окрестность узла в графе: кто связан с ним на глубине 1–3.",
     {"query": {"type": "string"}, "depth": {"type": "integer", "default": 1}, "direction": {"type": "string", "enum": ["both", "in", "out"], "default": "both"}}),
    ("impact", "Что заденет правка файла: файлы, которые зависят от него напрямую и через цепочку (глубина 1–4), и тесты на него.",
     {"query": {"type": "string"}, "depth": {"type": "integer", "default": 2}, "runtime_evidence": {"type": "boolean", "default": False}, "routes":{"type":"boolean","default":False},
      "mode":{"type":"string","enum":["files","witnesses"],"default":"files"},
      "limit":{"type":"integer","minimum":1,"maximum":100},"offset":{"type":"integer","minimum":0},
      "max_tokens":{"type":"integer","minimum":384,"maximum":8192},"since":{"type":"string"}}),
    ("stats", "Сводка по карте: узлы и связи по видам, подсистемы, группы связности, хабы, файлы не на своём месте.", {}),
    ("coverage", "Охват карты по слоям: какая доля проекта описана в графе и что пропущено.", {}),
]


class Graph:
    """Граф из json с индексами для запросов; перечитывается, если файл изменился."""

    def __init__(self, root: Path, path: Path, *, lazy=False) -> None:
        self.root, self.path = root, path
        self._mtime = 0.0
        self.data: dict[str, Any] = {"nodes": [], "edges": []}
        if not lazy:
            self.reload()

    def reload(self) -> None:
        from .scope import authority
        from .config import load_config_public
        from .freshness import local, RECEIPT, PRIMARY_PENDING, metadata
        from .scope import stamp
        cfg=load_config_public(self.root)
        scope=authority(self.root,cfg)
        if scope is not None:
            if self.path != local(self.root,cfg.graph) or not self.path.is_file() or local(self.root,PRIMARY_PENDING).is_file():
                raise ValueError('Active scope requires a sealed canonical map; update first')
            saved=json.loads(local(self.root,RECEIPT).read_text('utf8'))
            if saved.get('authority') != stamp(scope) or saved.get('metadata') != metadata(self.root):
                raise ValueError('Active scope requires a current receipt; update first')
        if not self.path.is_file():
            self._build()
        stat = self.path.stat()
        mtime = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if mtime == self._mtime:
            return
        from .context import load_graph
        self.data = load_graph(self.path)
        self._mtime = mtime
        self.nodes = {n["id"]: n for n in self.data["nodes"]}
        self._exact_cache = None
        self.out: dict[str, list[dict[str, Any]]] = {}
        self.inc: dict[str, list[dict[str, Any]]] = {}
        self.owner = {i: i for i, n in self.nodes.items() if n["kind"] == "file"}
        for e in self.data["edges"]:
            self.out.setdefault(e["from"], []).append(e)
            self.inc.setdefault(e["to"], []).append(e)
            if e["rel"] in ("defines","declares") and e["from"] in self.owner:
                self.owner[e["to"]] = self.owner[e["from"]]

    def scope_stamp(self):
        """Recheck local visibility, not only graph mtime, before and after a call.

        A release manifest is mutable. An older client must never query its prior
        view after an actual narrowing or a change of the selectable profiles.
        Ordinary deleted source files remain available to regression planning.
        """
        from .freshness import metadata, CONFIG_PATH, MODEL, PRIMARY_PENDING, local
        if local(self.root,PRIMARY_PENDING).is_file():
            raise ValueError('Primary update is incomplete; retry update first.')
        from .config import load_config_public, private
        from .context import tracked_files
        cfg=load_config_public(self.root)
        from .scope import authority, stamp
        from .freshness import RECEIPT, outputs, receipt, digest_or_none
        scope=authority(self.root,cfg)
        if scope is not None:
            if self.path != local(self.root,cfg.graph) or self.data.get('source',{}).get('authority') != stamp(scope):
                raise ValueError('Active scope requires a sealed canonical map; update first')
            current=json.loads(local(self.root,RECEIPT).read_text('utf8'))
            artifacts=outputs(self.root,cfg)
            if current != receipt(self.root,cfg,artifacts) or not all(artifacts.values()):
                raise ValueError('Active scope receipt is stale; update first')
            files={n['path']:n.get('content_sha256') for n in self.data['nodes'] if n['kind']=='file'}
            if files != scope.pins:
                raise ValueError('Active scope inventory differs; update first')
        old = self.data.get('source', {}).get('metadata')
        if not isinstance(old, dict):
            return None  # legacy/test graph without content snapshot metadata
        now = metadata(self.root)
        tracked = set(tracked_files(self.root, config=cfg))
        old_paths = {n['path'] for n in self.data['nodes'] if n['kind']=='file'}
        changed_config = old.get(CONFIG_PATH) != now.get(CONFIG_PATH)
        changed_profile = old.get(MODEL) != now.get(MODEL)
        hidden = old_paths-tracked
        if changed_profile or any(changed_config or private(path) or (self.root/path).exists()
                                  for path in hidden):
            raise ValueError('Access scope changed; update the map before a new query.')
        return (now.get(CONFIG_PATH), now.get(MODEL), frozenset(tracked))

    def guarded(self, fn, args, *, workflow=False):
        from .cancellation import checkpoint
        checkpoint()
        from .freshness import PRIMARY_PENDING,local
        if local(self.root,PRIMARY_PENDING).is_file():
            raise ValueError('Primary update is incomplete; retry update first.')
        from .config import public_config_failure, PUBLIC_CONFIG_EXCEPTIONS
        try:
            if not workflow or self.path.is_file():
                self.reload()
            before = self.scope_stamp()
            checkpoint()
            text = fn(self, args)
            checkpoint()
            if before != self.scope_stamp():
                raise ValueError('Access scope changed; repeat after update.')
            return text
        except PUBLIC_CONFIG_EXCEPTIONS as exc:
            public=public_config_failure(self.root,exc)
            if public is not exc:
                raise public from None
            raise

    def _build(self) -> None:
        from projectmap.cli import build_and_write
        from projectmap.config import load_config

        config = load_config(self.root)
        build_and_write(self.root, config, self.path)

    def label(self, node_id: str) -> str:
        n = self.nodes.get(node_id)
        if not n:
            return node_id
        where = f" — {n['path']}:{n['line']}" if n.get("path") and n.get("line") else f" — {n['path']}" if n.get("path") else ""
        return f"{n['kind']} {n.get('label', node_id)}{where}"

    def exact_matches(self, query):
        """Lazy indexes of the current visible node dictionary only."""
        cache=getattr(self,"_exact_cache",None)
        if cache is None or cache[0] is not self.nodes or cache[1]!=len(self.nodes):
            exact,bsl,qualified,path_label={},{},{},{}
            def record(index, key, node):
                index.setdefault(key,[]).append(node)
            for node in self.nodes.values():
                if node["kind"] not in ("file","symbol"):continue
                key=node["id"].partition(":")[2]
                for value in dict.fromkeys((node["label"],key)):
                    record(exact,value,node)
                if node["kind"]=="symbol":
                    if node.get("lang")=="bsl":
                        for value in dict.fromkeys((node["label"].casefold(),key.casefold())):
                            record(bsl,value,node)
                    record(qualified,key.partition("::")[2],node)
                    if node.get("path"):
                        record(path_label,node["path"]+"::"+node["label"],node)
            cache=(self.nodes,len(self.nodes),exact,bsl,qualified,path_label)
            self._exact_cache=cache
        _,_,exact,bsl,qualified,path_label=cache
        hits=exact.get(query) or bsl.get(query.casefold())
        if not hits and "::" not in query and "." in query:
            hits=qualified.get(query)
        if not hits and "::" in query:
            hits=path_label.get(query)
        return list(hits or ())

    def find(self, query: str, kinds: tuple[str, ...] = SEARCH_KINDS, limit: int = 15) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        scored: list[tuple[int, str, dict[str, Any]]] = []
        for n in self.nodes.values():
            if n["kind"] not in kinds:
                continue
            label, path = str(n.get("label", "")).lower(), str(n.get("path", "")).lower()
            qual = n["id"].split("::", 1)[-1].lower() if "::" in n["id"] else label
            if q in (label, qual) or (n["kind"] == "file" and path == q):
                score = 0
            elif path.endswith("/" + q) or label.startswith(q) or qual.startswith(q):
                score = 1
            elif q in label or q in path or q in qual:
                score = 2
            elif any(q in str(k).lower() for k in n.get("keywords", [])):
                score = 3
            else:
                continue
            scored.append((score, label, n))
        scored.sort(key=lambda x: (x[0], len(x[1]), x[1]))
        return [n for _, _, n in scored[:limit]]

    def one(self, query: str, kinds: tuple[str, ...] = SEARCH_KINDS) -> dict[str, Any] | None:
        found = self.find(query, kinds, limit=1)
        return found[0] if found else None


def _limit(arguments: dict, default: int) -> int:
    return max(1, min(100, int(arguments.get("limit") or default)))


def _line(g: Graph, node_id: str, extra: str = "") -> str:
    return f"- {g.label(node_id)}{extra}"


def tool_search(g: Graph, a: dict) -> str:
    kinds = (a["kind"],) if a.get("kind") in SEARCH_KINDS else SEARCH_KINDS
    found = g.find(str(a.get("query", "")), kinds, _limit(a, 15))
    return "\n".join(_line(g, n["id"]) for n in found) or "ничего не найдено"


def tool_symbol(g: Graph, a: dict) -> str:
    found = g.find(str(a.get("query", "")), ("symbol",), 8)
    if not found:
        return "символ не найден"
    out = []
    for n in found:
        calls = sum(1 for e in g.inc.get(n["id"], []) if e["rel"] in CALL_RELATIONS)
        head = f"{n.get('label')} ({n.get('sub') or 'символ'}) — {n.get('path')}:{n.get('line')}; вызовов: {calls}"
        for key in ("sig", "doc"):
            if n.get(key):
                head += f"\n    {n[key]}"
        out.append(head)
    return "\n".join(out)


def tool_file(g: Graph, a: dict) -> str:
    n = g.one(str(a.get("query", "")), ("file",))
    if not n:
        return "файл не найден"
    fid = n["id"]
    defined = [g.nodes[e["to"]] for e in g.out.get(fid, []) if e["rel"] == "defines"]
    deps: dict[str, int] = {}
    users: dict[str, int] = {}
    for e in g.data["edges"]:
        if e["rel"] not in IMPACT_RELATIONS:
            continue
        src, dst = g.owner.get(e["from"]), g.owner.get(e["to"])
        if src == fid and dst and dst != fid:
            deps[dst] = deps.get(dst, 0) + 1
        elif dst == fid and src and src != fid:
            users[src] = users.get(src, 0) + 1
    top = lambda d: ", ".join(f"{g.nodes[k]['path']} ({v})" for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:8]) or "—"  # noqa: E731
    lines = [f"{n['path']} — подсистема {n.get('group')}, группа связности {n.get('community')}",
             f"fan-in {n.get('fan_in', 0)}, fan-out {n.get('fan_out', 0)}, нестабильность {n.get('instability')}, правок {n.get('churn', 0)}",
             f"ключевые слова: {', '.join(n.get('keywords', [])) or '—'}",
             f"определяет ({len(defined)}): " + ", ".join(f"{s['label']}:{s['line']}" for s in defined[:15]),
             f"его используют: {top(users)}", f"он использует: {top(deps)}"]
    for rel, title in (("reads", "читает таблицы"), ("writes", "пишет в таблицы"), ("reads_env", "читает переменные")):
        names = sorted({g.nodes[e["to"]]["label"] for s in defined for e in g.out.get(s["id"], []) if e["rel"] == rel and e["to"] in g.nodes})
        if names:
            lines.append(f"{title}: {', '.join(names[:12])}")
    routes = sorted({g.nodes[e["from"]]["label"] for s in defined for e in g.inc.get(s["id"], []) if e["rel"] == "handles"})
    if routes:
        lines.append("роуты: " + ", ".join(routes[:12]))
    tests = sorted({g.nodes[g.owner[e["from"]]]["path"] for s in defined for e in g.inc.get(s["id"], []) if e["rel"] == "covers" and e["from"] in g.owner})
    lines.append("тесты: " + (", ".join(tests[:10]) or "нет"))
    return "\n".join(lines)


def _calls(g: Graph, a: dict, incoming: bool) -> str:
    n = g.one(str(a.get("query", "")), ("symbol",))
    if not n:
        return "функция не найдена"
    edges = [e for e in (g.inc if incoming else g.out).get(n["id"], []) if e["rel"] in CALL_RELATIONS]
    seen, lines = set(), [f"{g.label(n['id'])}: {'вызывают' if incoming else 'вызывает'} {len(edges)}"]
    for e in edges:
        other = e["from"] if incoming else e["to"]
        if other not in seen and len(seen) < _limit(a, 20):
            seen.add(other)
            lines.append(_line(g, other, f" (×{e.get('n', 1)})" if (e.get("n") or 1) > 1 else ""))
    return "\n".join(lines)


def tool_neighbors(g: Graph, a: dict) -> str:
    n = g.one(str(a.get("query", "")))
    if not n:
        return "узел не найден"
    depth, direction = max(1, min(3, int(a.get("depth") or 1))), a.get("direction") if a.get("direction") in ("in", "out") else "both"
    seen, queue, lines = {n["id"]}, deque([(n["id"], 0)]), [f"окрестность {g.label(n['id'])}, глубина {depth}:"]
    while queue and len(lines) < 80:
        node, d = queue.popleft()
        if d == depth:
            continue
        steps = ([(e["to"], "→", e["rel"]) for e in g.out.get(node, [])] if direction != "in" else []) + \
                ([(e["from"], "←", e["rel"]) for e in g.inc.get(node, [])] if direction != "out" else [])
        for other, arrow, rel in steps:
            if other not in seen and rel not in ("defines", "changed", "co_changes"):
                seen.add(other)
                queue.append((other, d + 1))
                lines.append(f"{'  ' * d}{arrow} {rel}: {g.label(other)}")
    return "\n".join(lines)


def _impact_scope(g: Graph):
    """Use the guarded, current path scope before resolving or traversing refs."""
    from .config import load_config_public
    from .context import tracked_files
    from .freshness import MODEL, metadata
    from .release import read_model, scoped_graph
    cfg = load_config_public(g.root)
    paths = set(tracked_files(g.root, config=cfg))
    journeys = getattr(g, 'profile_journeys', {})
    if metadata(g.root).get(MODEL):
        # Portable explicit-profile views can already be narrowed. Validate
        # release declarations against the canonical graph before intersecting.
        full = Graph(g.root, g.path) if hasattr(g, 'profile_paths') else g
        model = read_model(g.root, full.data, check_disk=False)
        active = model['profiles'][model['active']]
        paths &= set(active['pins'])
        if not hasattr(g, 'profile_paths'):
            journeys = active.get('journeys', {})
    if hasattr(g, 'profile_paths'):
        paths &= set(g.profile_paths)
    return scoped_graph(g, {'pins': paths, 'journeys': journeys})

def tool_impact(g: Graph, a: dict) -> str:
    original = g
    g = _impact_scope(g)
    if a.get("mode") == "witnesses":
        from .impact_witnesses import report
        return report(g,a)
    n = g.one(str(a.get("query", "")), ("file",))
    if not n:
        return "файл не найден"
    depth = max(1, min(4, int(a.get("depth") or 2)))
    users: dict[str, set[str]] = {}
    tests: dict[str, set[str]] = {}
    for e in g.data["edges"]:
        src, dst = g.owner.get(e["from"]), g.owner.get(e["to"])
        if not src or not dst or src == dst:
            continue
        if e["rel"] in IMPACT_RELATIONS:
            users.setdefault(dst, set()).add(src)
        elif e["rel"] == "covers":
            tests.setdefault(dst, set()).add(src)
    levels, seen, frontier = [], {n["id"]}, {n["id"]}
    for _ in range(depth):
        frontier = {s for f in frontier for s in users.get(f, ())} - seen
        if not frontier:
            break
        seen |= frontier
        levels.append(sorted(frontier))
    lines = [f"правка {n['path']} заденет {len(seen) - 1} файлов:"]
    for i, level in enumerate(levels, 1):
        lines.append(f"  глубина {i} ({len(level)}): " + ", ".join(g.nodes[x]["path"] for x in level[:15]) + (" …" if len(level) > 15 else ""))
    covering = sorted({g.nodes[t]["path"] for f in seen for t in tests.get(f, ())})
    if hasattr(g,'profile_journeys'):
        paths = {g.nodes[f]['path'] for f in seen}
        for rid, route in g.profile_journeys.items():
            if all(step.split('::',1)[0] in g.profile_paths for step in route['steps']) and any(step.split('::',1)[0] in paths for step in route['steps']) and any(t in g.profile_paths for t in route['tests']):
                lines.append('объявленный маршрут ' + rid + ': ' + ', '.join(t for t in route['tests'] if t in g.profile_paths))
                covering = sorted(set(covering).union(t for t in route['tests'] if t in g.profile_paths))
    lines.append("тесты, которые стоит прогнать: " + (", ".join(covering[:15]) or "не найдено"))
    if a.get("routes"):
        from .route_context import impact_routes
        lines.extend(impact_routes(g,n['id'],depth))
    if a.get("runtime_evidence"):
        from .coverage_ledger import render_projection
        lines.append("Runtime evidence (static suggestions above are inferred): " + render_projection(original, {g.nodes[f]["path"] for f in seen}))
    return "\n".join(lines)


def tool_stats(g: Graph, a: dict) -> str:
    stats, metrics = g.data.get("stats") or {}, g.data.get("metrics") or {}
    lines = [f"узлов {stats.get('nodes')}, связей {stats.get('edges')}", "узлы: " + ", ".join(f"{k} {v}" for k, v in (stats.get("by_kind") or {}).items()),
             "подсистемы: " + ", ".join(f"{k} {v}" for k, v in list((stats.get("by_group") or {}).items())[:12])]
    if metrics:
        lines.append(f"групп связности {len(metrics.get('communities', []))}, модулярность {metrics.get('modularity')}, согласие с подсистемами {metrics.get('agreement_with_groups')}")
        lines.append("хабы: " + ", ".join(h["path"] for h in metrics.get("hubs", [])[:8]))
        lines.append("не на своём месте: " + ", ".join(m["path"] for m in metrics.get("misplaced", [])[:8]))
    return "\n".join(lines)


def tool_coverage(g: Graph, a: dict) -> str:
    from projectmap.config import load_config
    from projectmap.context import ProjectContext
    from projectmap.coverage import render_text
    from projectmap.probes import run_probes

    return render_text(run_probes(ProjectContext(g.root, g.data, load_config(g.root))))


HANDLERS = {"search": tool_search, "symbol": tool_symbol, "file": tool_file, "callers": lambda g, a: _calls(g, a, True),
            "callees": lambda g, a: _calls(g, a, False), "neighbors": tool_neighbors, "impact": tool_impact, "stats": tool_stats, "coverage": tool_coverage}


TOOLS.extend(task_tools.TOOLS)
HANDLERS.update(task_tools.HANDLERS)


def tool_schemas() -> list[dict[str, Any]]:
    # All guarded tools already enforce an optional active-profile assertion.
    # Advertise the existing argument so closed schemas do not reject it before
    # scope.guard_call can distinguish a permitted profile from a denied one.
    profile={"type":"string","description":"Optional assertion of the active profile; never widens scope."}
    return [{"name": name, "description": about, "inputSchema": {"type": "object", "properties": dict({"profile":profile},**props), "required": task_tools.REQUIRED.get(name, ["query"] if "query" in props else []),"additionalProperties":False}}
            for name, about, props in TOOLS]


PROTOCOL_META = "io.modelcontextprotocol/protocolVersion"
CAPS_META = "io.modelcontextprotocol/clientCapabilities"
INFO_META = "io.modelcontextprotocol/serverInfo"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = ("Начните с task_context или context_many. ? = связь по имени. "
                "Проверьте код через get_symbol_source. Карта читает сохранённые файлы на диске; несохранённые буферы редактора недоступны.")


def error(mid, code, message, **data):
    detail = {"code": code, "message": message}
    if data:
        detail["data"] = data
    return {"jsonrpc": "2.0", "id": mid, "error": detail}


def _valid(value, spec):
    kind = spec.get("type")
    if kind == "string":
        return (isinstance(value,str) and spec.get('minLength',0)<=len(value)<=spec.get('maxLength',len(value))
                and value in spec.get('enum',[value]) and ('pattern' not in spec or re.search(spec['pattern'],value) is not None))
    if kind == "integer":
        return type(value) is int and spec.get("minimum", value) <= value <= spec.get("maximum", value)
    if kind == "boolean":
        return type(value) is bool
    if kind == "array":
        return (isinstance(value, list) and spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", len(value))
                and all(_valid(v, spec["items"]) for v in value))
    if kind=='object':
        if not isinstance(value,dict):return False
        props=spec.get('properties',{});required=spec.get('required',[])
        if not set(required)<=value.keys():return False
        if spec.get('additionalProperties') is False and not value.keys()<=props.keys():return False
        return all(_valid(v,props[k]) for k,v in value.items() if k in props)
    return True


def valid_arguments(args,schema):
    return isinstance(args,dict) and set(schema['required'])<=args.keys()<=schema['properties'].keys() and all(_valid(v,schema['properties'][k]) for k,v in args.items())


def handle(message: dict, graph: Graph, *, compact_catalog=False) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return error(None, -32600, "Invalid Request")
    method, mid, params = message["method"], message.get("id"), message.get("params", {})
    if "id" not in message:
        return None
    if type(mid) not in (str, int):
        return error(None, -32600, "Invalid id")
    if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
        return error(mid, -32602, "Invalid params")
    meta = params.get("_meta", {})
    modern = method == "server/discover" or PROTOCOL_META in meta or CAPS_META in meta
    info = {"name": SERVER_NAME, "version": __version__}
    if modern:
        version = meta.get(PROTOCOL_META)
        if not isinstance(version, str):
            return error(mid, -32602, "Missing protocolVersion")
        if version != PROTOCOL:
            return error(mid, -32022, "Unsupported protocol version", requested=version, supported=[PROTOCOL])
        if not isinstance(meta.get(CAPS_META), dict):
            return error(mid, -32602, "Missing clientCapabilities")
    # Legacy clients may initialize. No negotiated state leaks between requests.
    result = {}
    if compact_catalog:
        from . import compact_catalog as catalog
    instructions = catalog.INSTRUCTIONS if compact_catalog else INSTRUCTIONS
    if method == "initialize" and not modern:
        requested = params.get("protocolVersion")
        result.update(protocolVersion=requested if requested in LEGACY else LEGACY[0],
                      capabilities={"tools": {}}, serverInfo=info, instructions=instructions)
    elif method == "server/discover":
        result.update(supportedVersions=[PROTOCOL], capabilities={"tools": {}}, instructions=instructions)
    elif method == "tools/list":
        result["tools"] = catalog.schemas(tool_schemas()) if compact_catalog else tool_schemas()
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        # Gate native names at the public compact surface, not within the original dispatcher.
        # Invoke merely unwraps one exact native call, which then goes through the same
        # validation, handler flags, graph scope/path guards and error formatting.
        native = tool_schemas()
        native_names = {s["name"] for s in native}
        metadata_reply = None
        if compact_catalog and isinstance(name, str):
            if name in catalog.WRAPPERS:
                if not catalog.valid_wrapper(name, args, native, _valid):
                    return error(mid, -32602, "Invalid tool arguments")
                if name == catalog.SEARCH:
                    metadata_reply = catalog.search(native, args["query"], args.get("offset", 0))
                elif name == catalog.SCHEMA:
                    metadata_reply = next((s for s in native if s["name"] == args["name"]), None)
                    if metadata_reply is None:
                        name = None
                else:
                    name, args = args["name"], args["arguments"]
                    if name in catalog.WRAPPERS:
                        return error(mid, -32602, "Recursive wrapper invocation is unavailable")
            elif name not in catalog.DIRECT:
                name = None
        if metadata_reply is not None:
            result.update(content=[{"type": "text", "text": catalog.payload(metadata_reply)}], isError=False)
        elif not isinstance(name, str) or name not in HANDLERS or (compact_catalog and name not in native_names):
            if modern:
                return error(mid, -32602, "Unknown tool")
            result.update(content=[{"type": "text", "text": "Неизвестный инструмент"}], isError=True)
        else:
            schema = next(t["inputSchema"] for t in native if t["name"] == name)
            if not valid_arguments(args,schema):
                return error(mid, -32602, "Invalid tool arguments")
            try:
                handler = HANDLERS[name]
                from .scope import guard_call
                def invoke():
                    if getattr(handler,'independent_read',False):
                        return handler(graph,args)
                    return graph.guarded(handler,args,workflow=getattr(handler,'workflow_read',False))
                from .cancellation import checkpoint
                checkpoint()
                text = guard_call(graph.root,name,args,handler,invoke)
                checkpoint()
                result.update(content=[{"type": "text", "text": text}], isError=False)
            except Exception as exc:
                from .config import public_config_failure
                exc=public_config_failure(graph.root,exc)
                from .scope import MODEL
                if (graph.root/MODEL).exists():
                    exc=ValueError('Active-scope query unavailable; verify the current map and requested authority')
                result.update(content=[{"type": "text", "text": f"Ошибка: {exc}"}], isError=True)
    elif method != "ping":
        return error(mid, -32601, "Method not found")
    if modern:
        result.update(resultType="complete", _meta={INFO_META: info})
        if method in ("server/discover", "tools/list"):
            result.update(ttlMs=60000, cacheScope="private")
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(root: Path, graph_path: Path, *, compact_catalog=False) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    from queue import Queue
    from threading import Event,Lock,Thread
    from .cancellation import bound
    graph=Graph(root,graph_path,lazy=True)
    # One graph-owning worker preserves ordering and session state. The reader
    # can receive a cancellation even while the worker is in a tool call.
    inbox=Queue(maxsize=128);lock=Lock();pending={};eof=object()
    def read():
        try:
            for line in sys.stdin:
                line=line.strip()
                if not line:continue
                try:message=json.loads(line)
                except json.JSONDecodeError:
                    inbox.put((None,None,error(None,-32700,'Parse error')));continue
                if isinstance(message,dict) and message.get('jsonrpc')=='2.0' and message.get('method')=='notifications/cancelled' and 'id' not in message:
                    params=message.get('params',{});rid=params.get('requestId') if isinstance(params,dict) else None
                    if type(rid) in (str,int):
                        with lock:
                            event=pending.get(rid)
                            if event is not None:event.set()
                    continue
                rid=message.get('id') if isinstance(message,dict) else None
                event=None;duplicate=False
                if type(rid) in (str,int):
                    with lock:
                        if rid in pending:duplicate=True
                        else:event=Event();pending[rid]=event
                if duplicate:inbox.put((None,None,error(rid,-32600,'Duplicate outstanding request ID')))
                else:inbox.put((message,event,None))
        finally:inbox.put(eof)
    Thread(target=read,daemon=True,name='mcp-stdin').start()
    while True:
        item=inbox.get()
        if item is eof:break
        message,event,reply=item
        if reply is None:
            with bound(event):
                if event is None or not event.is_set():reply=handle(message,graph,compact_catalog=compact_catalog)
        if event is not None:
            with lock:
                # Once removed, a late cancellation cannot retract a completed response.
                if event.is_set():reply=None
                pending.pop(message['id'],None)
        if reply is not None:
            try:
                sys.stdout.write(json.dumps(reply,ensure_ascii=False)+'\n');sys.stdout.flush()
            except BrokenPipeError:return 0
    return 0


def client_config(root: Path) -> dict[str, Any]:
    """Фрагмент `.mcp.json` для подключения сервера к ИИ-клиенту (Claude Code, Cursor)."""
    server: dict[str, Any] = {"command": Path(sys.executable).as_posix(), "args": ["-m", "projectmap", "mcp", "--root", root.resolve().as_posix()]}
    package_parent = Path(__file__).resolve().parents[1]
    if "site-packages" not in package_parent.parts:  # запуск из исходников, пакет не установлен
        server["env"] = {"PYTHONPATH": package_parent.as_posix()}
    return {"mcpServers": {SERVER_NAME: server}}
