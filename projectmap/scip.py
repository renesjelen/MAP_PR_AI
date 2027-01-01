"""Read-only Python call navigation from a local SCIP index, independent of graph edges."""
from __future__ import annotations

import ast
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote, urlsplit

from .config import load_config
from .context import tracked_files
from .freshness import local, sha
from .knowledge_tools import revision
from .python_calls import dotted
from .release import require

STORE = ".projectmap/private-sessions/scip/current.bin"
LIMIT = 32 * 1024 * 1024
ENCODINGS = {1: "utf-8", 2: "utf-16-le", 3: "utf-32-le"}
STALE = "Обновите индекс SCIP и карту по одной ревизии."
INVALID = "Повреждён или не поддерживается индекс SCIP."
CONFLICT = "Конфликт SCIP. Источники указывают на разные определения."
UNRESOLVED = "Нет однозначного перехода по данным SCIP."


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _guard(path):
    return path.endswith((".py", ".pyi")) or path.rsplit("/", 1)[-1] in {
        "pyproject.toml", "pyrightconfig.json", "setup.cfg", "requirements.txt"}


def snapshot(g):
    """Guard the project, including newly added modules and third-file bindings."""
    live = {p for p in tracked_files(g.root, config=load_config(g.root)) if _guard(p)}
    if hasattr(g, "profile_paths") and not live.issubset(g.profile_paths):
        return None
    files = {n["path"]: n.get("content_sha256") for n in g.nodes.values()
             if n["kind"] == "file" and _guard(n["path"])}
    head = revision(g.root)
    require(live == set(files) and head == g.data["source"].get("git_head"), STALE)
    for path, expected in files.items():
        require(expected and sha(local(g.root, path)) == expected, STALE)
    raw = json.dumps([head, files], sort_keys=True, separators=(",", ":")).encode()
    return digest(raw)


def _range(occ):
    typed = occ.WhichOneof("typed_range")
    if typed == "single_line_range":
        r = occ.single_line_range
        return r.line, r.start_character, r.line, r.end_character
    if typed == "multi_line_range":
        r = occ.multi_line_range
        return r.start_line, r.start_character, r.end_line, r.end_character
    r = occ.range
    require(len(r) in (3, 4), INVALID)
    return r[0], r[1], r[0] if len(r) == 3 else r[2], r[-1]


def _position(line, byte, encoding):
    # The Python AST always uses UTF-8 byte columns; editors often count UTF-16.
    if line.isascii():
        return byte
    return len(line.encode("utf8")[:byte].decode("utf8").encode(ENCODINGS[encoding])) // (1 << (encoding - 1))


def _sites(g, path, text, encoding):
    """Only join exact identifier spans. A mention, a string or a comment is not a call."""
    lines = text.split("\n")
    symbols = defaultdict(list)
    for edge in g.out.get("file:" + path, ()):
        if edge["rel"] == "defines":
            n = g.nodes[edge["to"]]
            symbols[n["label"], n["line"], n.get("end_line")].append(n["id"])
    definitions, references = {}, defaultdict(list)
    for n in ast.walk(ast.parse(text)):
        if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = n.lineno if isinstance(n, ast.ClassDef) else min([n.lineno] + [e.lineno for e in n.decorator_list])
            ids = symbols[n.name, first, n.end_lineno]
            row = n.lineno - 1
            m = re.match(r"\s*(?:async\s+def|def|class)\s+([^\s:(\[]+)", lines[row])
            if not m or len(ids) != 1 or m[1] != n.name:
                continue
            start = len(lines[row][:m.start(1)].encode())
            end = start + len(m[1].encode())
            span = (row, _position(lines[row], start, encoding), _position(lines[row], end, encoding))
            definitions[span] = ids[0]
        elif isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)):
            query = dotted(n.func)
            if not query:
                continue
            row = n.func.end_lineno - 1
            end = n.func.end_col_offset
            word = query.rsplit(".", 1)[-1].encode()
            start = end - len(word)
            if start < 0 or lines[row].encode()[start:end] != word:
                continue
            span = (row, _position(lines[row], start, encoding), _position(lines[row], end, encoding))
            editor = (row, _position(lines[row], start, 2), _position(lines[row], end, 2))
            references[path, n.lineno, query].append((span, editor))
    return definitions, references


def _overridden(g, target):
    """Reuse the existing inheritance graph when the indexer omitted relationships."""
    n = g.nodes[target]
    if n.get("sub") not in ("method", "test") or "." not in target.partition("::")[2]:
        return False
    owner = target.rsplit(".", 1)[0]
    seen, pending = {owner}, [owner]
    while pending:
        for edge in g.inc.get(pending.pop(), ()):
            if edge["rel"] != "inherits" or edge["from"] in seen:
                continue
            child = edge["from"]
            if child + "." + n["label"] in g.nodes:
                return True
            seen.add(child)
            pending.append(child)
    return False


def _decode(g, raw, rev):
    from google.protobuf.message import DecodeError
    from .scip_wire import Index
    from .task_tools import _checked
    try:
        index = Index.FromString(raw)
    except DecodeError as exc:
        raise ValueError(INVALID) from exc
    meta = index.metadata
    tool = meta.tool_info
    require(meta.version == 0 and meta.text_document_encoding in (0, 1)
            and index.documents and len(index.documents) <= 50000, INVALID)
    require(re.fullmatch(r"[a-zA-Z0-9._+-]{1,64}", tool.name)
            and re.fullmatch(r"[a-zA-Z0-9._+-]{1,48}", tool.version), INVALID)
    uri = urlsplit(meta.project_root)
    require(uri.scheme == "file" and not uri.netloc and not uri.query and not uri.fragment
            and unquote(uri.path).rstrip("/") == unquote(urlsplit(g.root.as_uri()).path).rstrip("/"),
            "Корень проекта SCIP не совпадает с текущим.")
    providers = defaultdict(set)
    refs, documents, overridden = {}, set(), set()
    for doc in index.documents:
        path = doc.relative_path
        if tool.name == "scip-python":
            path = path.replace("\\", "/")
        require(path.endswith(".py") and path not in documents and "file:" + path in g.nodes
                and all(part not in ("", ".", "..") for part in path.split("/"))
                and ":" not in path and "\\" not in path, "Документ SCIP вне области карты.")
        documents.add(path)
        require(doc.language.lower() in ("", "python", "py"), INVALID)
        encoding = doc.position_encoding
        if not encoding and tool.name == "scip-python":
            encoding = 2  # Pyright emits JavaScript string offsets, including in scip-python 0.6.8.
        require(encoding in ENCODINGS, "Неизвестны единицы координат SCIP.")
        text = _checked(g, path)
        if doc.text:
            require(doc.text.replace("\r\n", "\n").replace("\r", "\n") == text, STALE)
        else:
            # An index without source text needs independent evidence of its input.
            # scip-python emits the requested project version in each module symbol.
            require(tool.name == "scip-python" and any(
                o.symbol_roles & 1 and _version(o.symbol) == rev for o in doc.occurrences), STALE)
        try:
            targets, calls = _sites(g, path, text, encoding)
        except (SyntaxError, RecursionError) as exc:
            raise ValueError(INVALID) from exc
        for entry in doc.symbols:
            for rel in entry.relationships:
                if rel.is_implementation and rel.symbol != entry.symbol:
                    overridden.add((path if rel.symbol.startswith("local ") else "", rel.symbol))
        occs = defaultdict(set)
        lines = text.split("\n")
        for occ in doc.occurrences:
            if not occ.symbol:
                continue
            row, a, endrow, b = _range(occ)
            require(0 <= row <= endrow < len(lines) and min(a, b) >= 0 and
                    (row != endrow or a <= b), INVALID)
            require(a <= len(lines[row].encode(ENCODINGS[encoding])) // (1 << (encoding-1))
                    and b <= len(lines[endrow].encode(ENCODINGS[encoding])) // (1 << (encoding-1)), INVALID)
            if row != endrow or a == b:
                continue
            span = row, a, b
            roles = occ.symbol_roles
            if roles & (2 | 4 | 64):
                continue
            symbol = (path if occ.symbol.startswith("local ") else "", occ.symbol)
            if roles & 1:
                if span in targets:
                    require(doc.text or _version(occ.symbol) == rev, STALE)
                    providers[symbol].add((targets[span], span, encoding))
            else:
                occs[span].add(symbol)
        for key, sites in calls.items():
            refs[key] = [(occs[span], span, editor, encoding) for span, editor in sites]
    if any(doc.text for doc in index.documents):
        # Without a revision on each symbol require a complete local Python snapshot.
        python_files = {n["path"] for n in g.nodes.values()
                        if n["kind"] == "file" and n["path"].endswith(".py")}
        require(python_files == documents, STALE)
    resolved = {}
    for key, sites in refs.items():
        # One raw declaration observation per exact terminal identifier range.
        # The line-level selector remains a conservative query, never a dedup key.
        for names, use, editor, enc in sites:
            site_key = (*key, tuple(editor))
            if site_key in resolved:
                resolved[site_key] = None
                continue
            if len(names) != 1:
                if names:
                    resolved[site_key] = None
                continue
            identity = next(iter(names))
            choices = providers.get(identity, ())
            if len(choices) > 1:
                resolved[site_key] = None
            elif choices:
                target, definition, defenc = next(iter(choices))
                if identity in overridden or _overridden(g, target):
                    resolved[site_key] = "overridden"
                    continue
                resolved[site_key] = (target, dict(use=list(use), definition=list(definition),
                    units=[enc, defenc], utf16=list(editor),
                    symbol_identity_sha256=digest(identity[1].encode("utf8"))))
    return dict(tool=tool.name, version=tool.version, documents=len(documents),
                links=sum(isinstance(v, tuple) for v in resolved.values()),
                link_basis="static_declaration_candidates",
                overridden=sum(v == "overridden" for v in resolved.values()),
                ambiguous=sum(v is None for v in resolved.values())), resolved


def _version(symbol):
    # SCIP package names can escape spaces by doubling them.
    parts = symbol.replace("  ", "_").split(" ", 4)
    return parts[3] if len(parts) == 5 else ""


def _read(path, cap):
    require(path.is_file() and 0 < path.stat().st_size <= cap, INVALID)
    with path.open("rb") as stream:
        raw = stream.read(cap + 1)
    require(0 < len(raw) <= cap, INVALID)
    return raw


def _active(g):
    f = local(g.root, STORE)
    if not f.exists():
        return None
    rev = snapshot(g)
    if rev is None:
        return None
    data = _read(f, LIMIT + 128)
    require(len(data) > 128 and data[:64] == rev.encode(), STALE)
    raw = data[128:]
    stamp = digest(raw)
    require(stamp.encode() == data[64:128], INVALID)
    cached = getattr(g, "_scip_cached", None)
    if not cached or cached[0] is not g.nodes or cached[1] != stamp:
        info, links = _decode(g, raw, rev)
        cached = g.nodes, stamp, dict(info, revision=rev, index=stamp), links
        g._scip_cached = cached
    return cached[2:]


def command(root, args):
    from .mcp_server import Graph
    path = local(root, STORE)
    if args.detach:
        path.unlink(missing_ok=True)
        return dict(active=False)
    graph = local(root, load_config(root).graph)
    require(graph.is_file(), "Сначала выполните update.")
    g = Graph(root, graph)
    if args.status:
        state = _active(g)
        return dict(active=True, **state[0]) if state else dict(active=False)
    rev = snapshot(g)
    if args.snapshot:
        return dict(revision=rev, git_head=g.data["source"].get("git_head"))
    raw = _read(args.attach, LIMIT)
    info, _ = _decode(g, raw, rev)
    require(info["links"] or info["ambiguous"] or info["overridden"], "Нет поддержанных вызовов Python в SCIP.")
    require(snapshot(g) == rev, STALE)
    stamp = digest(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    require(local(root, STORE) == path, INVALID)
    handle = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(handle.name)
    try:
        with handle:
            handle.write(rev.encode() + stamp.encode() + raw)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return dict(active=True, revision=rev, index=stamp, **info)


def choose(g, path, number, name, local_id, *, observed_id=None, occurrence=None):
    """Preserve a separately verified import on invalidation, never pick a side on conflict."""
    from .explore import navigation_authority
    if navigation_authority(g) is not None:
        # Optional imported declaration/observed artifacts have no integrated
        # active-scope proof. Do not open the private index on this path.
        require(not observed_id, "Observed dispatch has no active-scope evidence proof")
        if local_id:
            return local_id, None
        raise ValueError("Optional SCIP declaration has no active-scope evidence proof")
    try:
        state = _active(g)
    except (OSError, ValueError, ImportError) as exc:
        if local_id and not observed_id:
            return local_id, dict(status="ignored")
        raise ValueError("SCIP недоступен. Проверьте индекс и ревизию.") from exc
    if observed_id:
        require(not local_id or local_id == observed_id, "Наблюдение расходится с явным импортом.")
    if state:
        info, links = state
        key = path, number, name
        if occurrence is not None:
            # Legacy line-only evidence can veto a conflict, never prove the
            # selected exact occurrence. Fresh _decode emits only range keys.
            legacy_key = key
            key = (*key, tuple(occurrence))
            if legacy_key in links:
                require(key not in links, CONFLICT)
                legacy = links[legacy_key]
                if legacy == "overridden" and observed_id:
                    return observed_id, None
                require(legacy and legacy != "overridden", UNRESOLVED)
                require(local_id or observed_id, UNRESOLVED)
                target, _ = legacy
                require(not local_id or local_id == target, CONFLICT)
                require(not observed_id or observed_id == target, CONFLICT)
                return local_id or observed_id, dict(status="ignored")
        else:
            possible = [k for k in links if len(k) == 4 and k[:3] == key]
            require(len(possible) <= 1, UNRESOLVED)
            if possible:
                key = possible[0]
        if key in links:
            entry = links[key]
            if entry == "overridden" and observed_id:
                return observed_id, None
            require(entry != "overridden", "Нет однозначного перехода. Найдено переопределение метода, фактическая реализация зависит от объекта.")
            require(entry, UNRESOLVED)
            target, spans = entry
            require(not local_id or local_id == target, CONFLICT)
            require(not observed_id or observed_id == target, CONFLICT)
            # A SCIP reference is a declared symbol, not proof of unconditional
            # call binding. Lexical absence/refusal cannot be upgraded by SCIP.
            independent = local_id or observed_id
            proof = dict(status="confirmed" if independent else "advisory", **spans)
            proof.update({k:info[k] for k in ("tool", "version", "revision", "index")})
            # Provider declaration and native/observed binding have distinct bases.
            proof["relation"] = "declaration_reference"
            proof["binding_basis"] = ("native_source" if local_id else
                                      "observed_dispatch" if observed_id else "external_advisory")
            proof["source_document"] = {"path": path, "text_digest": g.nodes["file:" + path]["text_sha256"]}
            target_path = g.nodes[target]["path"]
            proof["target_document"] = {"path": target_path,
                                        "text_digest": g.nodes["file:" + target_path]["text_sha256"],
                                        "symbol_id": target}
            if not independent:
                proof.update(candidate=target, reason="independent_binding_unproven")
                return None, proof
            return target, proof
    if observed_id:
        return observed_id, None
    if not local_id:
        raise ValueError("Нет однозначного перехода по явному импорту Python. Проверьте строку и индекс 0.19.0+.")
    return local_id, None
