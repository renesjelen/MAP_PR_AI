"""Read-only, advisory regression planning against the last pre-edit index."""
from __future__ import annotations

import json
from collections import defaultdict, deque

from . import __version__
from .build import build_graph
from .config import load_config
from .freshness import MODEL, RECEIPT, differences, local, metadata, outputs, receipt
from .paths import is_test_path
from .release import read_json, read_model, require, scoped_graph
from .task_tools import resolve

LINKS = {'calls', 'calls_ref', 'covers', 'imports', 'runs', 'inherits', 'calls_api',
         'handles', 'handled_by', 'depends_on', 'refers_to'}


def files(data):
    return {n['path']: n for n in data['nodes'] if n['kind'] == 'file'}


def symbol_changes(before, after, changed):
    def index(data):
        return {n['id'][4:]: n.get('body_sha256') for n in data['nodes']
                if n['kind'] == 'symbol' and n['path'] in changed}
    a, b = index(before), index(after)
    return dict(added=sorted(b.keys() - a.keys()), removed=sorted(a.keys() - b.keys()),
                modified=sorted(s for s in a.keys() & b.keys() if a[s] and b[s] and a[s] != b[s]),
                unknown_bodies=sum(not (a[s] and b[s]) for s in a.keys() & b.keys()))


def walk(data, scope, seeds, depth):
    """One shortest witness per file, never joining edges from different snapshots."""
    paths = {n['id']: n.get('path') for n in data['nodes'] if n.get('path') in scope}
    incoming, dependencies = defaultdict(list), defaultdict(set)
    for edge in data['edges']:
        if edge['rel'] not in LINKS:
            continue
        a, b = paths.get(edge['from']), paths.get(edge['to'])
        if not a or not b or a == b:
            continue
        weak = (edge.get('how') in ('unique', 'url_only', 'cargo_use') or
                edge['rel'] in ('imports', 'refers_to', 'calls_ref') or
                (edge['rel'] == 'covers' and not edge.get('line')))
        incoming[b].append((a, weak, edge))
        dependencies[a].add(b)
    # Ambiguous HTTP tests are real literal request candidates, not unique handler coverage.
    # Include their registration host as an advisory dependency so changing include order
    # cannot silently drop a dispatch test. Never add a covers edge to the graph.
    for node in data['nodes']:
        if node.get('kind') != 'route' or not node.get('http_test_candidates'):
            continue
        targets = {node.get('path')} | {v.get('host') for v in node.get('contract', {}).get('order', [])}
        for site in node['http_test_candidates']:
            src = paths.get(site.get('test'))
            if not src or not is_test_path(src):
                continue
            for dst in sorted(t for t in targets if t in scope and t != src):
                incoming[dst].append((src, True, {'rel':'calls_api', 'how':'http_candidate', 'line':site.get('line')}))
                dependencies[src].add(dst)
    seen = {p: dict(distance=0, inferred=False) for p in sorted(seeds & files(data).keys())}
    todo = deque(seen)
    boundary = set()
    while todo:
        path = todo.popleft()
        parent = seen[path]
        for src, weak, edge in sorted(incoming[path], key=lambda v: (v[1], v[0], v[2]['rel'])):
            if src in seen:
                continue
            if parent['distance'] >= depth:
                boundary.add(src)
                continue
            seen[src] = dict(distance=parent['distance'] + 1, via=path, relation=edge['rel'],
                             line=edge.get('line'), how=edge.get('how'),
                             inferred=parent['inferred'] or weak)
            todo.append(src)
    return seen, sorted(boundary), dependencies


RANK = {'symbol': 0, 'changed': 1, 'shared_resource': 1, 'dependent': 2, 'inferred': 3, 'mandatory': 4}


def route_reasons(routes, reached, seeds, symbols, trees):
    # A test file importing a dependency is not proof that every case in it was affected.
    reasons, by_resource = {}, defaultdict(list)
    for key, route in sorted(routes.items()):
        steps = {q.partition('::')[0] for q in route['steps']}
        match = sorted(((steps | set(route.get('files', []))) & reached) | (set(route['tests']) & seeds))
        exact = sorted(symbols.intersection(route['steps']))
        if match:
            if exact:
                reason = 'symbol'
            elif seeds.intersection(match):
                reason = 'changed'
            elif any(not tree[path]['inferred'] for path in match for tree in trees if path in tree):
                reason = 'dependent'
            else:
                reason = 'inferred'
            reasons[key] = dict(reason=reason, matched=match, symbols=exact)
        for resource in route.get('resources', []):
            by_resource[resource].append(key)
    # Expand declared resources only from a change or a strong dependency.
    # An inferred import must not promote a whole network of neighbors.
    queue = deque(sorted((k for k in reasons if reasons[k]['reason'] != 'inferred'),
                         key=lambda k: RANK[reasons[k]['reason']]))
    while queue:
        key = queue.popleft()
        for resource in routes[key].get('resources', []):
            for other in by_resource.pop(resource, []):
                if other not in reasons or reasons[other]['reason'] == 'inferred':
                    reasons[other] = dict(reason='shared_resource', via=key, resource=resource,
                                          matched=reasons.get(other, {}).get('matched', []))
                    queue.append(other)
    return reasons


def selection(profile, reasons, reached, seeds, available):
    mandatory = set(profile.get('mandatory_journeys', []))
    journeys, tests, checks = {}, {}, {}
    def priority(key):
        return RANK[reasons.get(key, {}).get('reason', 'mandatory')]
    for key in sorted(reasons.keys() | mandatory, key=lambda k: (priority(k), k)):
        route = profile['journeys'][key]
        journeys[key] = dict(**reasons.get(key, dict(reason='mandatory')), required=key in mandatory,
                             title=route['title'], tests=route['tests'], states=route['states'],
                             invariants=route['invariants'], negative=route.get('negative', []),
                             steps=route['steps'], contract=route['contract'])
    for key, check in sorted(profile.get('checks', {}).items()):
        path = check.get('test')
        ids = set(check['journeys'])
        required = check.get('required', False) or bool(ids & mandatory)
        if required or ids.intersection(reasons) or path in seeds:
            rank = 0 if path in seeds else min(map(priority, ids), default=RANK['mandatory'])
            checks[key] = dict(entrypoint=check['entrypoint'], test=path, journeys=sorted(ids),
                               priority=rank, required=required, available=path in available if path else None)
    all_tests = {t for r in journeys.values() for t in r['tests']}
    all_tests.update(c['test'] for c in checks.values() if c['test'])
    all_tests.update(p for p in reached if is_test_path(p))
    for path in sorted(all_tests):
        ids = [k for k, r in journeys.items() if path in r['tests']]
        tests[path] = dict(journeys=ids, graph_match=path in reached,
                           required=bool(mandatory.intersection(ids)) or any(
                               c['required'] and c['test'] == path for c in checks.values()),
                           available=path in available)
    return journeys, tests, checks


def baseline(g, cfg):
    source = g.data.get('source', {})
    legacy=source.get('version') in ('0.11.0','0.12.0','0.13.0','0.14.0','0.14.1','0.15.0','0.16.0','0.17.0','0.17.1','0.18.0','0.19.0','0.20.0a1','0.20.0a2','0.20.0a3','0.20.0a4','0.20.0a5','0.20.0a6','0.20.0a7','0.20.0a8','0.20.0a9','1.0.0rc1','1.0.0rc2','1.0.0rc3','1.0.0rc4','1.0.0rc5','1.0.0rc6','1.0.0rc7')
    require(legacy or source.get('version') == __version__, 'Требуется исходная карта этой версии до правок.')
    require(source.get('metadata') == metadata(g.root),
            'Изменились настройки, адаптеры или release.json. Восстановите базовый профиль для сравнения.')
    artifacts = outputs(g.root, cfg)
    path = local(g.root, RECEIPT)
    if not path.is_file():
        require(not legacy,'Нужен проверенный индекс прежней версии')
        return artifacts, False
    saved = read_json(path)
    require(isinstance(saved, dict) and isinstance(saved.get('artifacts'), dict)
            and saved['artifacts'].get(str(cfg.graph)) == artifacts[str(cfg.graph)],
            'Граф расходится с последним update. Проверьте исходную карту.')
    expected=receipt(g.root,cfg,artifacts)
    if legacy:
        expected['version']=source['version']
        require(saved==expected,'Не совпадает проверенная карта прежней версии')
    return artifacts, saved==expected


def regression_plan(g, args):
    require(not set(args) - {'queries', 'profile', 'depth', 'compact', 'runtime_evidence'}, 'Допустимы queries, profile, depth, compact')
    depth = args.get('depth', 4)
    require(type(depth) is int and 0 <= depth <= 20, 'Глубина от 0 до 20')
    cfg = load_config(g.root)
    artifacts, sealed = baseline(g, cfg)
    name, profile, bound = None, {}, g
    if local(g.root, MODEL).is_file():
        model = read_model(g.root, g.data, check_disk=False)
        name = args.get('profile', model['active'])
        from .scope import assert_profile, authority
        assert_profile(authority(g.root, cfg), name)
        require(name in model['profiles'], 'Неизвестный профиль ' + str(name))
        profile = model['profiles'][name]
        bound = scoped_graph(g, profile)
    else:
        require('profile' not in args, 'В проекте нет release.json')
    resolved = {q: resolve(bound, q) for q in args.get('queries', [])}
    planned = {q: n['path'] for q, n in resolved.items()}
    changes = differences(g.root, g.data, cfg)
    require(not changes['configuration'], 'Настройки изменились во время анализа')
    changed = set().union(*changes.values())
    snapshots = {'baseline': g.data}
    if changed:
        snapshots['working'] = build_graph(g.root, cfg, history_limit=0)
    live = snapshots.get('working', g.data)
    current = files(live)
    if changed:
        old = files(g.data)
        delta = (old.keys() ^ current.keys()) | {
            p for p in old.keys() & current.keys()
            if not old[p].get('content_sha256') or old[p]['content_sha256'] != current[p]['content_sha256']}
        require(changed == delta and live['source']['metadata'] == g.data['source']['metadata'],
                'Состав изменений или профиль изменились во время анализа. Повторите запрос.')
    scope = set(profile['pins']) if profile else set(files(g.data)) | current.keys()
    seeds = (changed & scope) | set(planned.values())
    witnesses, limits, errors, edges = {}, {}, {}, {}
    reached = set()
    for key, data in snapshots.items():
        witnesses[key], limits[key], edges[key] = walk(data, scope, seeds, depth)
        reached.update(witnesses[key])
        errors[key] = sorted(p for p, n in files(data).items()
                             if p in witnesses[key] and n.get('analysis', {}).get('error'))
    symbols = symbol_changes(g.data, live, changed & scope)
    exact = {n['id'][4:] for n in resolved.values() if n['kind'] == 'symbol'}
    exact.update(symbols['modified'] + symbols['removed'] + symbols['added'])
    reasons = route_reasons(profile.get('journeys', {}), reached, seeds, exact, witnesses.values())
    journeys, tests, checks = selection(profile, reasons, reached, seeds, current)
    # Each seed needs its own witness. A shortest path from another seed cannot stand in for it.
    supported = set()
    for snapshot, tree in witnesses.items():
        hits = {p for p in tests.keys() & tree.keys() if tests[p]['available']}
        for key in reasons:
            r = journeys[key]
            if any(tests[t]['available'] for t in r['tests']):
                hits.update(r.get('matched', []))
        layer = hits & tree.keys()
        covered = set(layer)
        for _ in range(depth):
            layer = {dep for p in layer for dep in edges[snapshot][p]} - covered
            covered.update(layer)
            if not layer:
                break
        supported.update(covered)
    missing = sorted(p for p, t in tests.items() if not t['available'])
    outside = sorted(changed - scope)
    gaps = sorted(seeds - supported)
    warnings = []
    weak = any(node['inferred'] for tree in witnesses.values() for node in tree.values())
    for condition, code in ((not sealed, 'unsealed_baseline'), (outside, 'outside_profile'),
                            (changes['unverified'], 'unknown_hash'), (any(limits.values()), 'depth_limit'),
                            (any(errors.values()), 'parse_errors'), (missing, 'missing_tests'),
                            (gaps, 'no_test_witness'), (not profile.get('journeys'), 'no_declared_journeys'),
                            (weak, 'inferred_links'),
                            (changes['removed'], 'removed_files'), (changes['added'], 'new_files')):
        if condition:
            warnings.append(code)
    # Ensure no edit or concurrent update silently changes the basis of the plan.
    require(not any(differences(g.root, live, cfg).values()) and outputs(g.root, cfg) == artifacts,
            'Проект менялся во время анализа. Повторите запрос.')
    from .behavior import compare as compare_behavior
    behavior=compare_behavior(g.data,live)
    if behavior['changes']:warnings.append('behavior_changed')
    if not behavior['available']:warnings.append('behavior_unavailable')
    previous_files=files(g.data)
    file_groups={p:(current.get(p) or previous_files.get(p) or {}).get('group') for p in sorted(reached|seeds|set(outside))}
    from .processes import review as process_review
    processes=process_review(g.data,live,set(seeds)|set(outside),changed=changed)
    result = dict(schema=1, processes=processes, behavior=behavior,file_groups=file_groups, mode='advisory', profile=name, version=profile.get('version'),
                  graph_sha256=artifacts[str(cfg.graph)], sealed_baseline=sealed,
                  tests_executed=False, can_skip_tests=False, depth=depth,
                  changes=changes, planned=planned, outside_profile=outside,
                  seeds=sorted(seeds), symbols=symbols,
                  journey_order=list(journeys),
                  check_order=sorted(checks, key=lambda k: (checks[k]['priority'], k)),
                  impact=witnesses, truncated_at=limits, parse_errors=errors,
                  journeys=journeys, tests=tests, checks=checks, missing_tests=missing,
                  without_test_witness=gaps, warnings=warnings,
                  review_required=bool(warnings), granularity='file')
    if args.get('runtime_evidence'):
        from .coverage_ledger import rerun_suggestions
        # The projection filters current visibility and source attribution.
        # Historic observation priority does not alter required checks or PASS.
        result['observed_reruns']=rerun_suggestions(g,seeds)
    if args.get('compact'):
        # Keep every selected ID, file and warning. Exclude verbose chains and contract text.
        result.update(compact=True, impacted_counts={k:len(v) for k,v in witnesses.items()},
                      journeys={k:v['reason'] for k,v in journeys.items()},
                      required_journeys=[k for k,v in journeys.items() if v['required']],
                      required_checks=[k for k,v in checks.items() if v['required']],
                      manual_checks=[k for k,v in checks.items() if v['entrypoint']=='manual'],
                      tests=sorted(tests), required_tests=sorted(k for k,v in tests.items() if v['required']))
        del result['impact'], result['checks']
        return json.dumps(result, ensure_ascii=False, separators=(',', ':'))
    return json.dumps(result, ensure_ascii=False, indent=2)
