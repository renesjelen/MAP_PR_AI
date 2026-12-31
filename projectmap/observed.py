"""Opt-in observations of Python method dispatch. No inference for unseen receivers."""
from __future__ import annotations

import ast
import collections
import hashlib
import json
import os
from pathlib import Path
import sys
import types

SKIP = {'.git', '.venv', 'venv', 'node_modules', '.projectmap', '__pycache__',
        'private-sessions', '.codex', '.tox', '.mypy_cache', 'site-packages'}
MAX_SOURCE = 2_000_000
MAX_FILES = 4000
MAX_EVENTS = 50000
MAX_REPORT = 16_000_000


def digest(b):
    return hashlib.sha256(b).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


class _OutsideScope(ValueError):
    pass


def snapshot(root, *, allowed=None):
    root = Path(root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Expected a project directory')
    files = {}
    total = 0
    def fail(err):
        raise err
    for parent, subdirs, names in os.walk(root, onerror=fail):
        directory = Path(parent)
        subdirs[:] = [n for n in subdirs if n not in SKIP and
                      (directory/n).resolve() == directory/n]
        for name in names:
            if not name.endswith(('.py', '.pyi')):
                continue
            p = directory/name
            if allowed is not None and p.relative_to(root).as_posix() not in allowed:
                raise _OutsideScope('Trace includes files outside graph')
            if p.resolve() != p or not p.is_file():
                raise ValueError('Unexpected Python path')
            size = p.stat().st_size
            total += size
            if size > MAX_SOURCE or total > 64_000_000 or len(files) >= MAX_FILES:
                raise ValueError('Use a smaller source directory')
            files[p.relative_to(root).as_posix()] = digest(p.read_bytes())
    if not files:
        raise ValueError('No Python files under root')
    return files


def _codes(c):
    yield c
    for const in c.co_consts:
        if isinstance(const, types.CodeType):
            yield from _codes(const)


def _parsed(path, expected):
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError('Source changed')
    tree = ast.parse(data, filename=str(path))
    # Resolve syntax only. Binding and dispatch come from the running interpreter.
    sites = collections.defaultdict(list)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if not isinstance(node.func.value, ast.Name):
            continue
        # For an explicit unbound method call (Base.method(self)), record only
        # the name of the first ordinary positional argument. The interpreter
        # supplies identity and actual method owner; syntax alone never proves it.
        first = node.args[0].id if node.args and isinstance(node.args[0], ast.Name) else None
        sites[node.lineno, node.func.attr].append((node.func.value.id, node.col_offset, first))
    code = compile(data, str(path), 'exec', dont_inherit=True)
    return sites, frozenset(_codes(code))


def _verified_method(frame, caller, label, first=None):
    code = frame.f_code
    if not code.co_argcount or not code.co_varnames or code.co_varnames[0] != 'self':
        return None
    receiver = frame.f_locals.get('self')
    if receiver is None:
        return None
    cls = type(receiver)
    # No getattr on user objects and no execution of properties or descriptors.
    if type(cls) is not type:
        return None
    bound = caller.f_locals.get(label)
    if bound is receiver:
        owners = cls.__mro__
    else:
        # An explicit class call does not perform virtual dispatch on self.
        # Require the actual bound class, receiver identity from the AST's first
        # argument, and class membership via the interpreter's actual MRO.
        bound = caller.f_locals[label] if label in caller.f_locals else caller.f_globals.get(label)
        arg = caller.f_locals.get(first) if first is not None else None
        if type(bound) is not type or not any(c is bound for c in cls.__mro__) or arg is not receiver:
            return None
        owners = bound.__mro__
        if any(type(c) is not type for c in owners):
            return None
    for owner in owners:
        if code.co_name not in vars(owner):
            continue
        func = vars(owner)[code.co_name]
        if type(func) is not types.FunctionType or func.__code__ is not code:
            return None
        values = (cls.__module__, cls.__qualname__, owner.__qualname__)
        if not all(_qualified(v) for v in values):
            return None
        return '.'.join(values[:2]), values[2] + '.' + code.co_name
    return None


def _qualified(name):
    return isinstance(name, str) and 0 < len(name) <= 500 and all(
        part.isidentifier() for part in name.split('.'))


class Capture:
    """One explicit, trusted local scenario on the current thread. Never runs at import."""
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        self.report = None

    def __enter__(self):
        if sys.getprofile() is not None:
            raise RuntimeError('A profiler is already active')
        self.report = None
        self.files = snapshot(self.root)
        self.by_file = {os.path.normcase(str(self.root/k)): k for k in self.files}
        self.parsed = {}
        self.counts = collections.Counter()
        self.failed = False
        self.hook = self._event
        sys.setprofile(self.hook)
        return self

    def _checked(self, name, code):
        if name not in self.parsed:
            self.parsed[name] = _parsed(self.root/name, self.files[name])
        sites, codes = self.parsed[name]
        if code not in codes:
            raise ValueError('Loaded code differs from source')
        return sites

    def _event(self, frame, event, arg):
        if event != 'call' or frame.f_back is None or self.failed:
            return
        try:
            caller, code = frame.f_back, frame.f_code
            if not code.co_varnames or code.co_varnames[0] != 'self':
                return
            src = self.by_file.get(os.path.normcase(caller.f_code.co_filename))
            dst = self.by_file.get(os.path.normcase(code.co_filename))
            if not src or not dst:
                return
            line = caller.f_lineno
            hits = self._checked(src, caller.f_code).get((line, code.co_name), ())
            if len(hits) != 1:
                return
            label, column, first = hits[0]
            m = _verified_method(frame, caller, label, first)
            if m is None:
                return
            self._checked(dst, code)
            receiver, qual = m
            key = (src, line, column, label+'.'+code.co_name, receiver, dst, code.co_firstlineno, qual)
            self.counts[key] += 1
            if len(self.counts) > MAX_EVENTS:
                self.failed = True
        except Exception:
            # Drop the entire capture on instrumentation failure. Do not mask app exceptions.
            self.failed = True

    def __exit__(self, kind, value, tb):
        if sys.getprofile() is self.hook:
            sys.setprofile(None)
        else:
            self.failed = True
        self.parsed.clear()
        if kind is not None:
            return False
        if self.failed or self.files != snapshot(self.root):
            raise ValueError('Capture was interrupted or sources changed')
        events = [list(k)+[v] for k,v in sorted(self.counts.items())]
        self.report = {'format': 1, 'source': digest(encode(self.files)), 'events': events}
        return False

    def save(self, path):
        if self.report is None:
            raise ValueError('No completed scenario')
        path = Path(path)
        payload = encode(dict(self.report, checksum=digest(encode(self.report))))
        if len(payload) > MAX_REPORT:
            raise ValueError('Trace is too large')
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            raise FileExistsError('Refusing to overwrite an existing trace')
        with path.open('xb') as fd:
            fd.write(payload)


STORE = ".projectmap/private-sessions/observations/current.json"
ORIGINS = ".projectmap/private-sessions/observations/origins.json"
INVALID = "Повреждён журнал наблюдений Python."
STALE = "Журнал не соответствует доступным файлам карты. Проверьте проект, профиль и версию."


def _validate(g, raw):
    """Validate a previously captured, trusted trace. Never import project code here."""
    from .release import require
    try:
        record = json.loads(raw)
        require(isinstance(record, dict) and record.pop("checksum", None) == digest(encode(record)), INVALID)
        require(set(record) == {"format", "source", "events"} and record["format"] == 1, INVALID)
        events = record["events"]
        require(isinstance(events, list) and 0 < len(events) <= MAX_EVENTS, INVALID)
        targets = collections.defaultdict(set)
        for row in events:
            require(isinstance(row, list) and len(row) == 9, INVALID)
            src, line, col, query, cls, dst, start, symbol, count = row
            require(isinstance(src, str) and isinstance(dst, str) and src.endswith(".py")
                    and dst.endswith(".py") and _qualified(query) and query.count(".") == 1
                    and _qualified(cls) and "." in cls and _qualified(symbol) and "." in symbol
                    and symbol.rsplit(".", 1)[1] == query.split(".")[1]
                    and all(type(i) is int and i > 0 for i in (line, start, count))
                    and type(col) is int and col >= 0, INVALID)
            targets[src, line, query, cls].add((dst, start, symbol, col))
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError(INVALID) from exc
    require(all("file:" + src in g.nodes and all("file:" + v[0] in g.nodes for v in group)
                for (src, _, _, _), group in targets.items()), STALE)
    return record["source"], targets


def _state(g, path):
    from .release import require
    # Fail before reading any excluded source or listing classes to a narrower profile.
    files = {k[5:]: n.get("content_sha256") for k, n in g.nodes.items()
             if k.startswith("file:") and k.endswith((".py", ".pyi"))}
    try:
        current = snapshot(g.root, allowed=files)
    except (OSError, ValueError) as exc:
        raise ValueError(STALE) from exc
    require(current == files, STALE)
    require(path.is_file() and 0 < path.stat().st_size <= MAX_REPORT, INVALID)
    with path.open("rb") as stream:
        raw = stream.read(MAX_REPORT + 1)
    require(len(raw) <= MAX_REPORT, INVALID)
    trace = digest(raw)
    cached = getattr(g, "_observed_cache", None)
    if cached is None or cached[0] is not g.nodes or cached[1] != trace:
        revision, targets = _validate(g, raw)
        cached = g.nodes, trace, revision, targets, {}
        g._observed_cache = cached
    _, _, revision, targets, sites = cached
    require(revision == digest(encode(current)), STALE)
    return raw, trace, targets, sites


def _origin_name(root, path):
    from pathlib import PurePosixPath
    from .freshness import metadata
    try:
        rel=Path(path).resolve(strict=True).relative_to(root).as_posix()
    except (OSError,ValueError):
        return None
    item=PurePosixPath(rel)
    if item.parent.as_posix() != ".projectmap" or item.suffix != ".json" or rel in metadata(root):
        return None
    return rel


def _origin_entries(root, source_revision):
    """Bounded receipt of observation handoffs validated in this source revision."""
    from .freshness import local
    try:
        path=local(root, ORIGINS)
        if not path.is_file() or path.stat().st_size>64000:
            return {}
        record=json.loads(path.read_bytes())
        checksum=record.pop("checksum")
        if checksum!=digest(encode(record)) or record.get("source")!=source_revision:
            return {}
        entries=record["entries"]
        if not isinstance(entries,dict) or len(entries)>64:
            return {}
        return {p:h for p,h in entries.items() if isinstance(p,str) and
                isinstance(h,str) and len(h)==64 and all(c in "0123456789abcdef" for c in h)
                and _origin_name(root, root/p)==p}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return {}


def _remember_origin(g, path, raw):
    from .freshness import atomic_text, local
    from .scope import authority
    from .config import load_config_public
    if authority(g.root,load_config_public(g.root)) is not None:
        # No additional observation-origin reads or publication under scope.
        return
    rel=_origin_name(g.root,path)
    if rel is None:
        return
    # Recheck the exact selected raw source file after validation; do not
    # record a path the caller has substituted after reading it.
    if Path(path).read_bytes()!=raw:
        raise ValueError(STALE)
    source=json.loads(raw)["source"]
    entries=_origin_entries(g.root,source)
    entries.pop(rel,None)
    entries[rel]=digest(raw)
    entries=dict(list(entries.items())[-64:])
    record=dict(source=source,entries=entries)
    atomic_text(local(g.root,ORIGINS),json.dumps(dict(record,checksum=digest(encode(record))),
                                               ensure_ascii=False,separators=(",",":")))


def auxiliary_trace_paths(g):
    """Only paths previously validated as trace handoffs; no path disclosure."""
    from .freshness import local
    from .scope import authority
    from .config import load_config_public
    if authority(g.root,load_config_public(g.root)) is not None:
        raise ValueError("Observed dispatch has no active-scope evidence proof")
    raw, _, _, _ = _state(g,local(g.root,STORE))
    return set(_origin_entries(g.root,json.loads(raw)["source"]))


def command(root, args):
    """Only the CLI may attach or detach a trusted, explicitly selected observation file."""
    import tempfile
    from .config import load_config
    from .freshness import local
    from .mcp_server import Graph
    from .release import require
    store = local(root, STORE)
    if args.detach:
        store.unlink(missing_ok=True)
        local(root,ORIGINS).unlink(missing_ok=True)
        return dict(active=False)
    if args.status and not store.exists():
        return dict(active=False)
    graph = local(root, load_config(root).graph)
    require(graph.is_file(), "Сначала выполните update.")
    g = Graph(root, graph)
    raw, trace, targets, _ = _state(g, store if args.status else args.attach)
    if not args.status:
        store.parent.mkdir(parents=True, exist_ok=True)
        require(store == local(root, STORE), INVALID)
        stream = tempfile.NamedTemporaryFile(dir=store.parent, delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(raw)
            require(_state(g, tmp)[1] == trace, STALE)
            # This path is now proved to hold a well-formed current-source
            # report. Origin metadata does not authorize or modify the trace.
            _remember_origin(g,args.attach,raw)
            tmp.replace(store)
        finally:
            tmp.unlink(missing_ok=True)
    info = dict(active=True, trace=trace, entries=len(targets),
                ambiguous=sum(len(group) > 1 for group in targets.values()))
    if args.at:
        info["receivers"] = _names(targets, args.at, args.query)
    return info


def choices(g, args):
    """Offer explicit receiver names, without selecting a method or reusing a receipt."""
    from .brief import wire
    from .budget import counter
    from .freshness import local
    from .release import require
    allowed = {"query", "at", "receiver", "max_tokens", "profile", "session", "with_revision"}
    require(not args.keys() - allowed, "При receiver=? не указывайте параметры строк.")
    budget = args.get("max_tokens", 768)
    require(type(budget) is int and 384 <= budget <= 8192, "Проверьте max_tokens")
    store = local(g.root, STORE)
    require(store.is_file(), "Нет подключённого журнала. Используйте observations --attach.")
    _, trace, targets, _ = _state(g, store)
    names = _names(targets, args["at"], args["query"])
    result = dict(view="receivers", trace=trace, total=len(names), receivers=[])
    count = counter(g.root)
    for name in names[:64]:
        if count(wire(dict(result, receivers=result["receivers"] + [name]))) > budget:
            break
        result["receivers"].append(name)
    return wire(result)


def _names(targets, at, query):
    return sorted({cls for p, line, q, cls in targets
                   if f"{p}:{line}" == at.replace("\\", "/") and q == query})


def resolve(g, path, number, query, receiver):
    """Look up one recorded site, including the class, within the caller's graph."""
    from .freshness import local
    from .release import require
    require(_qualified(receiver) and "." in receiver, "Укажите полное имя класса Python.")
    store = local(g.root, STORE)
    require(store.is_file(), "Нет подключённого журнала. Используйте observations --attach.")
    _, trace, targets, sites = _state(g, store)
    choices = targets.get((path, number, query, receiver))
    require(choices and len(choices) == 1, "Нет однозначного наблюдения для этого класса и вызова.")
    dst, start, symbol, col = next(iter(choices))
    key = "sym:" + dst + "::" + symbol
    node = g.nodes.get(key, {})
    require(node.get("line") == start and node.get("path") == dst
            and node.get("kind") == "symbol" and node.get("sub") in ("method", "test"), STALE)
    if path not in sites:
        sites[path] = _parsed(local(g.root, path), g.nodes["file:" + path]["content_sha256"])[0]
    label, method = query.split(".")
    require([site[:2] for site in sites[path].get((number, method), ())] == [(label, col)], INVALID)
    return key, dict(receiver=receiver, trace=trace)


def recheck(g, proof):
    from .freshness import local
    from .release import require
    require(_state(g, local(g.root, STORE))[1] == proof["trace"], STALE)
