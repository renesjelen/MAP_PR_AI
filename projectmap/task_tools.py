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
    ("get_symbol_source", "Проверенный код символа из сохранённого файла на диске (несохранённый буфер редактора не читается). Для вызова Python через импорт или подключённый SCIP укажите at=файл.py:строка вызова, query как в коде без скобок. receiver=? — классы из журнала, полное имя — наблюдавшийся переход. max_tokens — выборка, focus — буквальный текст, radius — соседи. with_revision — JSON для клиента без session. Для повтора с сохранённым ответом передайте session и since=receipt.", {"query": Q, "at": Q, "at_utf16": {"type":"array","description":"Optional exact terminal identifier [line0,start,end] in UTF-16 code units; half-open range.","minItems":3,"maxItems":3,"items":{"type":"integer","minimum":0,"maximum":2147483647}}, "receiver": Q, "signature_only": {"type": "boolean"}, "expected_revision": Q, "expected_proof": Q, **source_window.OPTIONS}),
    ("explore", "Вопрос или позиция в сохранённом коде. Различает подтверждение, гипотезу, неоднозначность, отсутствие, устаревание и блокировку. Для подтверждённого перехода верните source_request в get_symbol_source.",
     {"query": Q, "at": Q, "at_utf16": {"type":"array","minItems":3,"maxItems":3,"items":{"type":"integer","minimum":0,"maximum":2147483647}}, "receiver": Q, "max_tokens": {"type":"integer","minimum":384,"maximum":8192}}),
    ("trace_flow", "Кратчайший путь вызовов от query до target.", {"query": Q, "target": Q, "depth": INT, "effect":{"type":"string","enum":["reference","write"]}}),
    ("detect_changes", "Изменения относительно индекса и их влияние. До переиндексации.", {"routes":{"type":"boolean","default":False}}),
    ("task_context", "Текст задачи или имена. Бюджет o200k_base, без токенизатора консервативно по байтам.",
     {"query": Q, "max_tokens": {"type": "integer", "minimum": 64, "maximum": 8192}, "focus": Q, "graph_rank":{"type":"boolean","default":False}, "offset": INT, "since": dict(Q, description="Continuation receipt for the same query and visible snapshot"), "view": {"type":"string","enum":["candidates","action"]}, "session": Q, "source_since": Q, "task": Q}),
]
REQUIRED = {"context_many": ["queries"], "trace_flow": ["query", "target"], "explore": []}
CALLS = {"calls", "calls_ref"}


def _key(node):
    return node["id"].split(":", 1)[1]


def resolve(g, query):
    q = query.strip().replace("\\", "/")
    if not q:
        raise ValueError("Пустой запрос")
    if hasattr(g,"exact_matches"):
        hits=g.exact_matches(q)
    else:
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
    raise ValueError("Уточните один из вариантов: " + ", ".join(_key(n) for n in options[:8]) if options else "Нет в индексе")


def _text(g, path):
    from .config import private
    if private(path):
        return None
    root = g.root.resolve()
    from .scope import authority
    scope=authority(root)
    if scope is not None and path not in scope.pins:
        return None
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


def _at_call(g, at, query, receiver=None, occurrence=None):
    """Reconcile explicit imports and optional SCIP occurrences at the call site."""
    if not isinstance(at, str) or not re.fullmatch(r"[^:\r\n]+\.py:[1-9][0-9]{0,8}", at):
        raise ValueError("Укажите at в формате путь.py:номер строки вызова")
    if not isinstance(query, str) or not all(n.isidentifier() for n in query.split(".")):
        raise ValueError("Укажите написание вызова без скобок")
    path, _, line = at.replace("\\", "/").rpartition(":")
    root = "file:" + path
    if root not in g.nodes:
        raise ValueError("Файл вызова отсутствует в области поиска")
    from .explore import graph_revision, navigation_authority
    active_scope = navigation_authority(g)
    if active_scope is not None and receiver is not None:
        raise ValueError("Observed dispatch has no active-scope evidence proof")
    revision = graph_revision(g, check_disk=True) if receiver is None else None
    text = _checked(g, path)
    from .python_calls import call_occurrences, collect, direct_local_definition
    import ast
    try:
        sites = call_occurrences(text, int(line), query)
        tree = ast.parse(text)
        bindings = collect(tree)
        lexical_key = (int(line), query)
        lexical_status = ("no_native_binding_proof" if lexical_key not in bindings.sites
                          else "native_lexical_refusal" if bindings.sites[lexical_key] is None
                          else "native_binding_candidate")
    except (SyntaxError, RecursionError, UnicodeError) as exc:
        raise ValueError("Python call syntax cannot be verified") from exc
    if receiver is not None and len(sites) != 1:
        raise ValueError("Observed receipt does not identify a unique source occurrence")
    if occurrence is not None:
        if not isinstance(occurrence, list) or len(occurrence) != 3 or any(type(x) is not int or x < 0 for x in occurrence):
            raise ValueError("at_utf16 must be [line0,start,end]")
        sites = [x for x in sites if x["utf16"] == occurrence]
    if len(sites) != 1:
        raise ValueError("Ambiguous or absent exact Python call occurrence; specify at_utf16")
    call_site = dict(sites[0], binding_status=lexical_status,
                     source_sha256=g.nodes[root]["text_sha256"])
    owners = [root] + [e["to"] for e in g.out.get(root, ()) if e["rel"] == "defines"]
    matches = {}
    for owner in owners:
        for edge in g.out.get(owner, ()):
            if edge["rel"] not in ("calls", "covers"):
                continue
            for number, name, via, guards in edge.get("sites", ()):
                if number == int(line) and name == query:
                    matches[edge["to"]] = (via, guards)
    if len(matches) > 1:
        raise ValueError("Нет однозначного перехода по явному импорту Python.")
    key = next(iter(matches), None)
    # A cached graph route must never contradict the current lexical refusal.
    if lexical_status == "native_lexical_refusal":
        key = None
    via, guards = matches.get(key, ([], []))
    if key:
        call_site["binding_status"] = "verified_native_route"
    elif lexical_status == "native_binding_candidate":
        call_site["binding_status"] = "native_route_unresolved"
    elif lexical_status == "no_native_binding_proof" and receiver is None and occurrence is not None:
        local = direct_local_definition(tree, int(line), query)
        if local is not None:
            # Reuse the structured-claim graph consistency check, not its
            # broader source/alternative replay. Only this visible file is read.
            from .graphbuf import symbol_id
            from .structured_claim import _graph_candidates
            owner_id = symbol_id(path, local["owner"])
            target_id = symbol_id(path, local["target"])
            owner_node, target_node = g.nodes.get(owner_id), g.nodes.get(target_id)
            def same_definition(node, span):
                return (node is not None and node.get("kind") == "symbol" and
                        node.get("path") == path and
                        [node.get("line"), node.get("end_line")] == span)
            if same_definition(owner_node, local["owner_span"]) and same_definition(target_node, local["target_span"]):
                exact, fallback = _graph_candidates(g, owner_id, int(line), query)
                if not exact and {x[0] for x in fallback} == {target_id}:
                    if graph_revision(g, check_disk=True) != revision:
                        raise ValueError("Source snapshot changed during local definition verification")
                    key = target_id
                    call_site["binding_status"] = "native_local_definition"
                    call_site["local_definition"] = dict(local, revision=revision)
    for dep in {p for p, _ in via}.union(guards) - {path}:
        if "file:" + dep not in g.nodes:
            raise ValueError("Переход недоступен в области поиска")
        _checked(g, dep)
    from .scip import choose
    observed_id = observation = None
    if receiver is not None:
        from .observed import resolve as resolve_observed
        observed_id, observation = resolve_observed(g, path, int(line), query, receiver)
        graph_revision(g, check_disk=True, observed=True)
    key, proof = choose(g, path, int(line), query, key, observed_id=observed_id,
                        occurrence=call_site["utf16"])
    if proof and proof.get("status") == "advisory":
        proof["binding_status"] = call_site["binding_status"]
    return (g.nodes[key] if key else None), [f"{p}:{n}" for p, n in via], proof, observation, call_site


def get_symbol_source(g, args):
    from .explore import navigation_authority
    active_scope = navigation_authority(g)
    if active_scope is not None and args.get("receiver") is not None:
        raise ValueError("Observed dispatch has no active-scope evidence proof")
    bound_revision = args.get("expected_revision")
    bound_proof = args.get("expected_proof")
    if bound_revision is not None or bound_proof is not None:
        from .explore import graph_revision, proof_digest
        if (not args.get("with_revision") or args.get("receiver") == "?" or
                not isinstance(bound_revision, str) or not re.fullmatch(r"[0-9a-f]{64}", bound_revision) or
                not isinstance(bound_proof, str) or not re.fullmatch(r"[0-9a-f]{64}", bound_proof) or
                args.get("signature_only")):
            raise ValueError("Для подтверждённого explore передайте весь source_request")
        if graph_revision(g, check_disk=True, observed=bool(args.get("receiver"))) != bound_revision:
            raise ValueError("Обновите индекс: снимок explore изменён")
    via = proof = observation = call_site = None
    if "at_utf16" in args and "at" not in args:
        raise ValueError("at_utf16 requires at")
    if "receiver" in args and ("at" not in args or not isinstance(args["receiver"], str)):
        raise ValueError("Для receiver укажите at и класс Python.")
    if args.get("receiver") == "?":
        from .observed import choices
        return choices(g, args)
    if "at" in args:
        node, via, proof, observation, call_site = _at_call(
            g, args["at"], args["query"], args.get("receiver"), args.get("at_utf16"))
        if node is None:
            # Declaration advisory, intentionally not a source destination or
            # a transition receipt. The source consumer must not navigate it.
            if bound_revision is not None or args.get("signature_only"):
                raise ValueError("Independent call binding is unproven")
            from .budget import counter
            from .brief import wire
            candidate = g.nodes.get(proof.get("candidate"))
            if not candidate or candidate.get("kind") != "symbol":
                raise ValueError("Declaration unavailable in visible graph")
            _checked(g, candidate["path"])
            row = dict(view="advisory", status="unproven", reason="independent_binding_unproven",
                       declaration=proof, call_site=call_site,
                       declaration_basis="declaration_only",
                       declaration_request={"query": _key(candidate), "with_revision": True})
            limit=args.get("max_tokens",768)
            if type(limit) is not int or not 384<=limit<=8192:
                raise ValueError("Invalid max_tokens")
            if counter(g.root)(wire(row)) <= limit:
                return wire(row)
            return wire(dict(view="advisory", status="unproven",
                             reason="independent_binding_unproven", partial=True,
                             binding_status=call_site["binding_status"]))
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
        result = source_window.excerpt(g, node, args, body, first, document=text, via=via,
                                       scip=proof, observed=observation, call_site=call_site)
        if observation:
            from .observed import recheck
            recheck(g, observation)
        if call_site and call_site.get("binding_status") == "native_local_definition":
            from .explore import graph_revision
            if graph_revision(g, check_disk=True) != call_site["local_definition"]["revision"]:
                raise ValueError("Source snapshot changed during local definition retrieval")
        if bound_revision is not None:
            data = json.loads(result)
            if (not data.get("file_sha256") or not data.get("span") or
                    proof_digest(data) != bound_proof or graph_revision(g, check_disk=True, observed=bool(observation)) != bound_revision):
                raise ValueError("Обновите индекс: доказательство explore изменено")
        return result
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
    return _context_many_budget(full, budget, counter(g.root))


def _context_many_budget(full, budget, count):
    """Fit the legacy text or return a complete, explicitly incomplete JSON reply."""
    required = count(full)
    if required <= budget:
        return full
    # The unbounded result is text, not structured proof. A truncated prefix
    # could omit a stale/refusal line or imply a complete call chain. Return
    # no source or guessed continuation from that prefix.
    packet = dict(view="details_required", partial=True, reason="budget",
                  unit="bytes" if count("abc") == 3 else "o200k_base",
                  message="Неполный ответ")
    def encode(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    encoded = encode(packet)
    if count(encoded) > budget:
        raise ValueError("context_many budget cannot fit a typed refusal")
    for key, value in (("required", required),
                       ("next", "reduce_queries_or_limit_or_increase_max_tokens")):
        expanded = dict(packet, **{key: value})
        candidate = encode(expanded)
        if count(candidate) <= budget:
            packet, encoded = expanded, candidate
    return encoded


def _trace_endpoint(g, query):
    # Only BSL command nodes participate in this narrow static extension.
    q=query.strip().replace("\\", "/")
    if q.startswith('ui:'):
        q=q[3:]
    hits=[n for n in g.nodes.values() if n['kind']=='ui' and n.get('sub')=='bsl_form_command'
          and q.casefold() in (n['label'].casefold(),_key(n).casefold())]
    if not hits:
        return resolve(g, query)
    if len(hits)!=1:
        raise ValueError('Ambiguous BSL form command: '+q)
    # Do not silently select a command when its bare name is also a symbol.
    if q.casefold()==hits[0]['label'].casefold() and any(n['kind'] in ('file','symbol') and q.casefold() in (n['label'].casefold(),_key(n).casefold()) for n in g.nodes.values()):
        raise ValueError('Use exact form command ID: '+_key(hits[0]))
    return hits[0]


def trace_flow(g, args):
    effect=args.get('effect','reference')
    if effect not in ('reference','write'):raise ValueError('Unknown trace effect')
    if effect=='write':
        from .freshness import verify_public,local,sha
        if g.path!=local(g.root,load_config(g.root).graph) or not verify_public(g.root).get('ok'):
            raise ValueError('Static write proof requires current verified graph; update first')
        graph_hash=sha(g.path);g.reload()
    src, dst = (_trace_endpoint(g, args[key]) for key in ("query", "target"))
    if effect=='write' and src['id']==dst['id']:
        return 'No verified static BSL write witness; runtime not observed.'
    depth = min(16, max(1, int(args.get("depth", 8))))
    queue = deque([(src["id"], [])])
    seen = {src["id"]}
    while queue:
        key, chain = queue.popleft()
        if key == dst["id"]:
            checked = {src["path"], *(g.nodes[e["to"]]["path"] for e in chain)}
            for path in checked:
                meta=g.nodes["file:" + path]
                if meta.get("text_sha256"):
                    _checked(g, path)
                if (pin:=meta.get('analysis',{}).get('bsl_source_text_sha256')) and digest(_text(g,path))!=pin:
                    raise ValueError('Stale BSL XML source: '+path)
            rows = [g.label(src["id"])]
            for edge in chain:
                _check_import_edge(g, edge, checked)
                caller = g.nodes[edge["from"]]
                mark = "?" if edge.get("how") in ("unique", "url_only") else ""
                rows.append(f"{caller['path']}:{edge.get('line')} →{mark} " + g.label(edge["to"]))
            if effect=='write' and chain and chain[-1].get('how')=='bsl_static_write':
                if sha(g.path)!=graph_hash or not verify_public(g.root).get('ok') or sha(g.path)!=graph_hash:
                    raise ValueError('Static write proof became stale; update first')
                last=chain[-1];rows[-1]+=':'+str(last['metadata_line'])
                rows.append(f"Static 1C write site: {g.nodes[last['from']]['path']}:{last['line']}; factory line {last['factory_line']}; runtime not observed.")
                return '\n'.join(rows)
            if any(e.get("how") in ("bsl_form_xml","bsl_explicit_metadata") for e in chain):
                if chain and chain[-1].get("how")=="bsl_explicit_metadata":
                    rows[-1]+=":"+str(chain[-1]["metadata_line"])
                rows.append("Static 1C source evidence; runtime not observed.")
            return "\n".join(rows)
        if len(chain) < depth:
            for edge in g.out.get(key, []):
                if effect=='write':
                    allowed=(edge['rel']=='calls' and edge.get('how') in ('local','module') and g.nodes[edge['from']].get('lang')=='bsl' and g.nodes[edge['to']].get('lang')=='bsl' or edge['rel']=='handled_by' and edge.get('how')=='bsl_form_xml' or edge['rel']=='writes' and edge.get('how')=='bsl_static_write' and edge['to']==dst['id'])
                    if edge['to']==dst['id'] and edge.get('how')!='bsl_static_write':allowed=False
                else:
                    allowed=(edge['rel'] in CALLS | {'calls_api','handles','handled_by'} or edge['rel']=='refers_to' and edge.get('how')=='bsl_explicit_metadata')
                if allowed and edge['to'] not in seen:
                    seen.add(edge["to"])
                    queue.append((edge["to"], chain + [edge]))
    if effect=='write':return 'No verified static BSL write witness; unsupported or ambiguous flow; runtime not observed.'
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
                    lines.append(tool_impact(g, {'query':path,'routes':args.get('routes',False)}))
        return '\n'.join(lines) or 'Изменений относительно индекса нет'
    from subprocess import check_output, DEVNULL, CalledProcessError, TimeoutExpired
    config = load_config(g.root)
    try:
        raw = check_output(["git", "-C", str(g.root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"], stdin=DEVNULL,stderr=DEVNULL,timeout=12)
        paths = raw.decode("utf8").split("\0")
    except TimeoutExpired as exc:
        raise ValueError("Git inventory timed out; retry after verifying local Git access.") from exc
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
        lines.append(status + " " + path + "\n" + tool_impact(g, {"query": path,"routes":args.get("routes",False)}))
    return "\n".join(lines) or "Изменений относительно индекса нет"


def _variants(g, ordered, query, focus, count, budget, args=None):
    from .context_pages import variant_page
    return variant_page(g, ordered, query, focus, count, budget, args or {})


def task_context(g, args):
    from projectmap.budget import counter
    from .context_pages import facet_query, diverse, candidate_page
    if args.get("view")=="action":
        from .action_context import action_packet
        return action_packet(g,args)
    budget = min(8192, max(64, int(args.get("max_tokens", 500))))
    count = counter(g.root)
    query = args["query"].strip()
    focus = args.get("focus", "")
    words = re.findall(r"[\w$]+", query.lower())
    if not words:
        raise ValueError("Укажите задачу")
    ranked = []
    exact_keys = []
    for n in g.nodes.values():
        if n["kind"] not in ("file", "symbol"):
            continue
        name = n["label"].lower()
        exact = _key(n).lower() == query.lower() or name == query.lower()
        if exact:
            exact_keys.append(_key(n))
        score = 100 * exact + 20 * (name in words)
        hay = " ".join([_key(n), n.get("doc", ""), *n.get("keywords", [])]).lower()
        score += sum(1 for w in set(words) if len(w) >= 3 and w in hay)
        if score:
            ranked.append((-score, _key(n)))
    stale = False
    natural = len(words) >= 2 and not exact_keys
    reasons, details, facets = {}, {}, []
    if natural:
        from .lexical import rank
        expanded, facets = facet_query(g, query)
        ranked, reasons, stale = rank(g, expanded, _checked, details=details)
    # Optional vocabulary is scoped and only supplies candidates, never proof.
    hints = _text(g, ".projectmap/tasks.json")
    if hints:
        for terms, targets in json.loads(hints).items():
            if all(any(w.startswith(term) for w in words) for term in terms.lower().split()):
                ranked.extend((-10000 if natural else -50, name) for name in targets)
    if not ranked:
        if args.get('since') or args.get('offset'):
            raise ValueError('Continuation no longer matches; restart query')
        return "Обновите индекс" if stale else "Нет совпадений. Уточните имя."
    if args.get('graph_rank'):
        from .route_context import rerank
        from .mcp_server import _impact_scope
        ordered = rerank(_impact_scope(g), ranked)
    else:
        ordered = list(dict.fromkeys(q for _, q in sorted(ranked)))
    if natural and facets:
        ordered = diverse(g, ordered, facets, details, query, expanded)
    variants = _variants(g, ordered, query, focus, count, budget, args)
    if variants is not None:
        return variants
    # A fully qualified path is an exact selector, not a query for unrelated names.
    if exact_keys:
        ordered = list(dict.fromkeys(k for k in ordered if k in exact_keys))
    return candidate_page(g, ordered, args, reasons, count, budget, stale=stale, facets=facets)


from .explore import explore

HANDLERS = {fn.__name__: fn for fn in (context_many, get_symbol_source, trace_flow, detect_changes, task_context, explore)}


def structured_report(g, args):
    from .structured_report import structured_report as build
    return build(g, args)


TOOLS.append(("structured_report",
              "Verify exact Python call-site report. sites: path.py:line:spelling. "
              "Optional draft is the visible report JSON; one deterministic repair. "
              "verify rejects unsupported claims, navigate returns explicit warnings.",
              {"sites": BATCH, "mode": {"type": "string", "enum": ["verify", "navigate"]},
               "observations_json":dict(Q,description="Optional legacy observations JSON array or projectmap.lsp-observations.v2 envelope; compare only."), "draft": {"type": "string"}, "repair": {"type": "boolean"}, "profile": Q}))
REQUIRED["structured_report"] = ["sites"]
HANDLERS["structured_report"] = structured_report

