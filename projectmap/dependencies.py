"""Reuse the structural edges produced before adapters. Never cache the final graph."""
import hashlib
import json
from itertools import islice
from collections import Counter, defaultdict, deque
import time
from .model import REF
from .python_calls import Link, BranchImport
from .graphbuf import file_id

RELATIONS = {'imports', 'covers', 'calls', 'calls_ref', 'handled_by', 'inherits'}
KEY = 'dependencies/v2'


def _interface(f):
    b = f.bindings
    # Definition identity and export interfaces are separate. A re-export edit
    # does not change the global pool of same-name definitions.
    symbols = [[s.name, s.qualname, s.kind] for s in f.symbols if s.kind != 'module']
    data = [f.language, symbols, f.modules, None if b is None else [b.exports, b.classes]]
    stamp = hashlib.sha256(json.dumps(data, default=vars, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return [stamp, symbols]


def _names(symbols):
    for name, qual, _ in symbols:
        yield name.casefold()
        yield qual.rsplit('.', 1)[-1].casefold()


def _uses(f):
    for call in f.calls:
        # Explicit and ambiguous lexical bindings return before the global
        # name-only fallback; new same-name definitions cannot change them.
        spelling = (call.qualifier + '.' if call.qualifier not in ('', REF) else '') + call.callee
        if (f.language == 'python' and f.bindings and call.line and call.qualifier != REF
                and (call.line, spelling) in f.bindings.sites):
            continue
        yield call.callee.casefold()
    for symbol in f.symbols:
        for base in symbol.bases:
            yield base.replace('::', '.').rsplit('.', 1)[-1].casefold()
    for element in f.elements:
        for handler in element.handlers:
            yield handler.rsplit('.', 1)[-1].casefold()


def _links(value):
    if isinstance(value, Link):
        yield value
    elif isinstance(value, BranchImport):
        yield value.link
    elif isinstance(value, tuple):
        for item in value:
            yield from _links(item)


def _guards(path):
    parts = path.split('/')
    for i in range(1, len(parts)):
        yield '/'.join(parts[:i] + ['__init__.py'])


def _module_keys(path, module):
    # Keys describe all potential paths, including absent files. Both strict
    # Python follow() and the ordinary import edge resolver are covered.
    if module.startswith('.'):
        level = len(module) - len(module.lstrip('.'))
        parents = path.split('/')[:-1]
        tail = module.lstrip('.').replace('.', '/')
        stem = '/'.join(parents[:max(len(parents)+1-level, 0)] + ([tail] if tail else []))
        paths = ('__init__.py',) if not stem else (stem+'.py',stem+'/__init__.py',stem+'.pyi')
        for candidate in paths:
            yield 'p:' + candidate.casefold()
            for guard in _guards(candidate):
                yield 'p:' + guard.casefold()
    else:
        stem = module.replace('.', '/')
        if stem:
            # FileIndex.find_suffix() may pick a package under any prefix;
            # strict follow() additionally checks root and src layouts.
            for candidate in (stem+'.py', stem+'/__init__.py'):
                yield 's:' + candidate.casefold()
                for guard in _guards(candidate):
                    yield 's:' + guard.casefold()


def _keys(path, f):
    keys = {'n:' + name for name in _uses(f)}
    if f.language != 'python':
        # Other resolvers are not yet indexed by module paths. Preserve their
        # previous conservative invalidation; Python chains remain independent.
        if f.imports or f.modules or (f.bindings and f.bindings.sites):
            keys.add('wide')
        return sorted(keys)
    keys.update('p:' + guard.casefold() for guard in _guards(path))
    modules = set()
    for imp in f.imports:
        modules.add(imp.module)
        modules.update(imp.module + ('' if imp.module.endswith('.') else '.') + name for name in imp.names)
    if f.bindings:
        b = f.bindings
        values = list(b.exports.values()) + list(b.sites.values())
        for mapping in b.classes.values():
            values.extend(mapping.values())
        for value in values:
            for link in _links(value):
                modules.add(link.module)
                if link.member:
                    modules.add(link.module + ('' if link.module.endswith('.') else '.') + link.member)
    elif f.calls or f.imports:
        keys.add('unknown')
    for module in modules:
        keys.update(_module_keys(path,module))
    return sorted(keys)


def _path_keys(path):
    p = path.casefold()
    yield 'p:' + p
    parts = p.split('/')
    for i in range(len(parts)):
        yield 's:' + '/'.join(parts[i:])


def _dirty(old, current, previous_keys, current_keys):
    # Build one inverted index across both snapshots (old consumers are needed
    # when a binding disappears). Never call a resolver to decide reuse.
    changed = {p for p in old.keys() | current.keys() if old.get(p) != current.get(p)}
    if not changed:
        return set(), {}, 'local'
    index = defaultdict(set)
    for table in (previous_keys,current_keys):
        for consumer,keys in table.items():
            if not isinstance(keys,list) or any(not isinstance(key,str) for key in keys):
                raise ValueError('invalid consumer keys')
            for key in keys:
                index[key].add(consumer)
    if index.get('unknown'):
        return set(current), {p:['unknown_dependency'] for p in current}, 'unknown_dependency'
    names = set()
    for path in changed:
        before = old.get(path,['',[]]);after = current.get(path,['',[]])
        for value in (before,after):
            if (not isinstance(value,list) or len(value)!=2 or not isinstance(value[1],list)
                    or any(not isinstance(s,list) or len(s)!=3 for s in value[1])):
                raise ValueError('invalid interface')
        left=Counter(map(tuple,before[1]));right=Counter(map(tuple,after[1]))
        names.update(_names((left-right).keys() | (right-left).keys()))
    reasons = defaultdict(set)
    queue = deque(sorted(changed))
    affected = set(changed)
    for p in changed:
        reasons[p].add('interface:'+p)
    for name in sorted(names):
        for consumer in index.get('n:'+name,()):
            reasons[consumer].add('name:'+name)
            if consumer not in affected:
                affected.add(consumer)
                queue.append(consumer)
    for consumer in index.get('wide',()):
        reasons[consumer].add('unsupported_path_resolver')
        if consumer not in affected:
            affected.add(consumer)
            queue.append(consumer)
    # Changed exports propagate through re-export chains and cycles. Old and
    # new keys make missing/new/renamed modules observable without a prior edge.
    while queue:
        provider=queue.popleft()
        for key in _path_keys(provider):
            for consumer in index.get(key,()):
                reasons[consumer].add('path:'+provider)
                if consumer not in affected:
                    affected.add(consumer)
                    queue.append(consumer)
    active = affected & current.keys()
    return active,{p:sorted(reasons[p]) for p in sorted(active)},'namespace'


class Dependencies:
    def __init__(self, cache, facts):
        self.cache = cache
        self.old = {}
        self.rows = {}
        self.dirty = set()
        self.stats = cache.dependencies = dict(resolved_calls=0, reused_calls=0, reused_edges=0,
                                                reused_files=0, reason='cold_or_invalid')
        if any(f.error for f in facts.values()):
            self.stats['reason'] = 'parse_error'
            return
        if any('#' in path or '::' in path for path in facts):
            self.stats['reason'] = 'non_unique_ids'
            return
        started = time.perf_counter()
        current = {p: _interface(f) for p, f in facts.items()}
        consumers = {p: _keys(p,f) for p,f in facts.items()}
        cache.pending[KEY] = [current, self.rows, consumers]
        try:
            old, rows, previous = cache.observations[KEY]
            if isinstance(old, dict) and isinstance(rows, dict) and isinstance(previous, dict) and set(previous)==set(old):
                self.dirty, reasons, reason = _dirty(old, current, previous, consumers)
                self.old = rows
                self.stats.update(reason=reason, dirty_files=len(self.dirty), dirty_reasons=reasons)
        except (KeyError, TypeError, ValueError, IndexError):
            pass
        self.stats['index_seconds'] = round(time.perf_counter()-started,6)

    def reuse(self, path, f, nodes, edges, counts):
        self.start = len(edges.items)
        self.stats['resolved_calls'] += len(f.calls)
        if path in self.dirty or path not in self.old or path not in self.cache.new:
            return False
        try:
            stamp, raw = self.old[path]
            if stamp != self.cache.new[path][0]:
                return False
            calls, rows = json.loads(raw)
            if (not isinstance(calls, dict) or not isinstance(rows, list)
                    or any(type(n) is not int or n < 0 for n in calls.values())
                    or sum(calls.values()) != len(f.calls)):
                return False
            # Validate the entire batch before touching the destination.
            batch = {}
            for e in rows:
                a, b, rel = key = e['from'], e['to'], e['rel']
                if (rel not in RELATIONS or key in edges.items or key in batch
                        or a not in nodes or b not in nodes or nodes[a]['path'] != path
                        or type(e['n']) is not int or e['n'] < 1 or type(e['line']) is not int):
                    return False
                batch[key] = e
        except (KeyError, TypeError, ValueError, IndexError, RecursionError):
            return False
        edges.items.update(batch)
        nodes[file_id(path)]['analysis']['calls'] = calls
        counts.update(calls)
        self.rows[path] = [stamp, raw]
        self.stats['resolved_calls'] -= len(f.calls)
        self.stats['reused_calls'] += len(f.calls)
        self.stats['reused_files'] += 1
        self.stats['reused_edges'] += len(batch)
        return True

    def remember(self, path, nodes, edges):
        if KEY not in self.cache.pending or path not in self.cache.new:
            return
        # The structural pass appends edges by source file. Freeze before
        # adapters merge information into existing edges.
        size = len(edges.items) - self.start
        added = list(islice(reversed(edges.items.values()), size))
        added.reverse()
        calls = nodes[file_id(path)]['analysis']['calls']
        raw = json.dumps([calls, added], ensure_ascii=False, separators=(',', ':'))
        self.rows[path] = [self.cache.new[path][0], raw]
