"""Opt-in release profiles and user journeys. All links come from a local declaration."""
from __future__ import annotations

import copy
import json
import re
from collections import defaultdict, deque

from .budget import counter
from .config import private
from .freshness import MODEL, local, metadata, sha


def strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Повтор ключа: {key}')
        result[key] = value
    return result


def read_json(path):
    def invalid(_):
        raise ValueError('Некорректное число JSON')
    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=strict_object,
                      parse_constant=invalid)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def words(val):
    return isinstance(val, str) and bool(val.strip())


def strings(values):
    return isinstance(values, list) and bool(values) and all(words(v) for v in values)


def valid_sha(v):
    return isinstance(v, str) and re.fullmatch('[0-9a-fA-F]{64}', v) is not None


def read_model(root, graph, *, check_disk=False):
    meta = metadata(root)
    require(meta.get(MODEL) and meta == graph.get('source', {}).get('metadata'),
            'Изменена конфигурация или release.json. Выполните update.')
    model = read_json(local(root, MODEL))
    require(isinstance(model, dict) and model.get('schema') == 1, 'Нужна схема release.json версии 1')
    profiles = model.get('profiles')
    require(isinstance(profiles, dict) and words(model.get('active')) and model['active'] in profiles,
            'Неизвестный активный профиль')
    from .scope import authority, stamp
    from .config import load_config
    scope = authority(root, load_config(root))
    require(scope is not None and graph.get('source',{}).get('authority') == stamp(scope),
            'Release graph authority is stale; update first')
    files = {n['path']: n for n in graph['nodes'] if n['kind'] == 'file'}
    symbols = {n['id'][4:]: n for n in graph['nodes'] if n['kind'] == 'symbol'}
    checked = {}
    for name, profile in profiles.items():
        require(words(name) and isinstance(profile, dict) and words(profile.get('version')),
                f'Не указана версия профиля {name}')
        pins = profile.get('pins')
        require(isinstance(pins, dict) and pins, f'Нет пинов в {name}')
        for path, digest in pins.items():
            require(not private(path) and valid_sha(digest), 'Invalid release pin')
            if name != model['active']:
                continue  # inactive declaration is syntactic, never current disk proof
            require(path in files, f'Active profile pin is missing: {path}')
            require(files[path].get('content_sha256') == digest.lower(), f'Active profile digest differs: {path}')
            if check_disk:
                if path not in checked:
                    checked[path] = sha(local(root, path))
                require(checked[path] == digest.lower(), f'Active profile source differs: {path}')
        for field in ('annotation_sources','workflow_sources'):
            source_declarations=profile.get(field,[])
            require(isinstance(source_declarations,list) and all(isinstance(p,str) and p in pins for p in source_declarations) and
                    len(set(source_declarations))==len(source_declarations), 'Invalid scoped source declaration')
        routes = profile.get('journeys', {})
        require(isinstance(routes, dict), f'{name}: journeys должен быть объектом')
        mandatory = profile.get('mandatory_journeys', [])
        require(isinstance(mandatory, list) and all(words(k) and k in routes for k in mandatory),
                f'{name}: неизвестный обязательный маршрут')
        for rid, route in routes.items():
            label = f'{name}/{rid}'
            require(words(rid) and isinstance(route, dict) and words(route.get('title')), f'{label}: нет названия')
            for field in ('steps', 'tests', 'states', 'invariants'):
                require(strings(route.get(field)), f'{label}: пустой {field}')
            require('terms' not in route or strings(route['terms']), f'{label}: неверный terms')
            for field in ('resources', 'negative'):
                if field in route:
                    require(strings(route[field]), f'{label}: неверный {field}')
            if 'files' in route:
                require(strings(route['files']) and all(p in pins for p in route['files']),
                        f'{label}: дополнительный файл вне пинов')
            for q in route['steps']:
                rel, sep, qual = q.partition('::')
                require(bool(sep and qual) and rel in pins, 'Invalid release step declaration')
                if name == model['active']:
                    require(q in symbols and symbols[q]['path'] in pins, f'Active profile step missing: {q}')
            for path in route['tests']:
                require(path in pins, f'{label}: тест вне пинов {path}')
            contract = route.get('contract')
            require(isinstance(contract, dict) and all(words(contract.get(k)) for k in ('input', 'output', 'error')),
                    f'{label}: укажите input/output/error')
        checks = profile.get('checks', {})
        require(isinstance(checks, dict), f'{name}: checks должен быть объектом')
        for key, check in checks.items():
            label = f'{name}/{key}'
            require(words(key) and isinstance(check, dict) and words(check.get('entrypoint')),
                    f'{label}: нет точки входа')
            ids = check.get('journeys')
            require(isinstance(ids, list) and all(words(k) and k in routes for k in ids)
                    and type(check.get('required', False)) is bool and (ids or check.get('required')),
                    f'{label}: укажите journeys или обязательную проверку')
            if 'nodeid' in check:
                node=check['nodeid']
                qual=node.partition('::')[2] if isinstance(node,str) else ''
                require(isinstance(node,str) and '::' in node and node.partition('::')[0]==check.get('test') and
                        re.fullmatch(r'[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*(?:\[[A-Za-z0-9_.-]+\])?',qual) and
                        check['entrypoint']!='manual' and len(node)<=500,
                        'Invalid exact declared test node')
            if check['entrypoint'] == 'manual':
                require('test' not in check, f'{label}: ручная проверка не имеет скрипта')
            else:
                path = check.get('test')
                require(words(path) and path in pins and all(path in routes[k]['tests'] for k in ids),
                        f'{label}: тест вне пинов или маршрута')
    return model


def selected(g, args):
    model = read_model(g.root, g.data, check_disk=True)
    name = args.get('profile', model['active'])
    if name != model['active']:
        raise ValueError('Requested profile is unavailable in active authority')
    return name, model['profiles'][name]


def scoped_graph(g, profile):
    """Limit both the hybrid and the lexical fallback to the selected, pinned files."""
    paths = profile['pins']
    bound = copy.copy(g)
    bound.nodes = {i: n for i, n in g.nodes.items() if n.get('path') in paths}
    bound.owner = {i: v for i, v in g.owner.items() if i in bound.nodes and v in bound.nodes}
    bound.inc, bound.out = {}, {}
    edges = []
    for edge in g.data['edges']:
        a, b = edge['from'], edge['to']
        if a in bound.nodes and b in bound.nodes:
            if edge.get("sites"):
                visible = [s for s in edge["sites"] if all(p in paths for p, _ in s[2])
                           and all(p in paths for p in s[3])]
                if not visible:
                    continue
                if len(visible) != len(edge["sites"]):
                    edge = dict(edge, sites=visible, n=len(visible), line=min(s[0] for s in visible))
            edges.append(edge)
            bound.inc.setdefault(b, []).append(edge)
            bound.out.setdefault(a, []).append(edge)
    bound.data = {**g.data, 'nodes': list(bound.nodes.values()), 'edges': edges}
    if 'row_annotations' in bound.data:
        bound.data['row_annotations']=[r for r in bound.data['row_annotations'] if r['anchor']['paths'] and set(r['anchor']['paths'])<=set(paths)]
    bound.profile_paths = set(paths)
    bound.profile_journeys = profile.get('journeys', {})
    return bound


def match_routes(profile, query):
    tokens = re.findall(r'[\w$]+', query.casefold())
    for rid, route in profile.get('journeys', {}).items():
        if query.casefold() == rid.casefold():
            yield rid, route
            continue
        for term in route.get('terms', []):
            parts = re.findall(r'[\w$]+', term.casefold())
            if parts and all(any(t.startswith(p) for t in tokens) for p in parts):
                yield rid, route
                break


def profile_task(g, args, search):
    manifest = local(g.root, MODEL)
    if not manifest.is_file() and not g.data.get('source', {}).get('metadata', {}).get(MODEL):
        if 'profile' in args:
            raise ValueError('В проекте нет release.json')
        return search(g, args)
    name, profile = selected(g, args)
    if args.get("view")=="action":
        # Action is a structured packet. Prefixing arbitrary text would break
        # JSON and its whole-packet budget; the scoped graph and receipt bind it.
        return search(scoped_graph(g, profile), dict(args, profile=name))
    prefix = f"[{name} / {profile['version']}]"
    count = counter(g.root)
    budget = min(8192, max(64, int(args.get('max_tokens', 500))))
    hits = list(match_routes(profile, args['query']))
    if hits:
        lines = [prefix + ' · объявленный маршрут']
        for rid, route in hits:
            lines.append(rid + ' ' + route['title'])
            for step in route['steps']:
                node = g.nodes['sym:' + step]
                lines.append(f"{node['path']}:{node['line']} {node['label']}")
    else:
        params = dict(args, max_tokens=max(64, budget - count(prefix + '\n')))
        # Preserve a complete candidate page, including its continuation receipt.
        text = prefix + '\n' + search(scoped_graph(g, profile), params)
        if count(text) <= budget:
            return text
        return prefix + '\n…' if count(prefix + '\n…') <= budget else '…'
    result = []
    for line in lines:
        if count('\n'.join(result + [line, '…'])) > budget:
            result.append('…')
            break
        result.append(line)
    return '\n'.join(result)


def step_evidence(g, route, pins):
    # A declared sequence is independent of evidence for static control flow.
    result = []
    for first, last in zip(route['steps'], route['steps'][1:]):
        source, target = 'sym:' + first, 'sym:' + last
        options = []
        for edge in g.out.get(source, ()):
            if edge['rel'] in ('calls', 'calls_ref') and edge['to'] == target:
                options.append([edge])
            elif edge['rel'] == 'calls_api' and g.nodes[edge['to']]['path'] in pins:
                for binding in g.out.get(edge['to'], ()):
                    if binding['rel'] == 'handles' and binding['to'] == target:
                        options.append([edge, binding])
        proofs = []
        for links in options:
            proofs.append(dict(inferred=any(e.get('how') in ('unique','url_only') for e in links),
                               edges=[dict(relation=e['rel'], how=e.get('how'), line=e.get('line'),
                                           to=g.nodes[e['to']]['label']) for e in links]))
        result.append(dict(source=first, target=last, static_evidence=proofs))
    return result


def release_context(g, args):
    name, profile = selected(g, args)
    routes = profile.get('journeys', {})
    data = dict(profile=name, version=profile['version'], files=len(profile['pins']),
                declared=True, tests_executed=False, journeys=sorted(routes))
    if args.get('journey'):
        key = args['journey']
        require(key in routes, 'Нет маршрута ' + key)
        route = routes[key]
        steps = []
        for q in route['steps']:
            sym = g.nodes['sym:' + q]
            steps.append(dict(symbol=q, line=sym['line'], language=sym.get('lang'),
                              signature=sym.get('sig'), sha256=profile['pins'][sym['path']]))
        data['route'] = {**route, 'steps': steps, 'links': step_evidence(g, route, profile['pins'])}
    return json.dumps(data, ensure_ascii=False, indent=2)


def release_impact(g, args):
    """Conservative reverse traversal within the current build, with explicit journey links."""
    from .task_tools import resolve
    name, profile = selected(g, args)
    bound = scoped_graph(g, profile)
    target = resolve(bound, args['query'])
    distance = {target['path']: 0}
    incoming = defaultdict(list)
    for edge in bound.data['edges']:
        if edge['rel'] not in {'calls', 'calls_ref', 'imports', 'covers', 'inherits', 'runs', 'refers_to', 'depends_on', 'handles', 'calls_api', 'handled_by'}:
            continue
        a, b = (bound.nodes[edge[k]]['path'] for k in ('from', 'to'))
        if a != b:
            incoming[b].append((a, edge))
    queue = deque(distance)
    causes = {}
    while queue:
        path = queue.popleft()
        if distance[path] >= args.get('depth', 4):
            continue
        for source, edge in incoming[path]:
            if source not in distance:
                distance[source] = distance[path] + 1
                causes[source] = dict(via=path, relation=edge['rel'], how=edge.get('how'),
                                      inferred=edge.get('how') in ('unique', 'url_only'))
                queue.append(source)
    routes = {}
    for rid, route in profile.get('journeys', {}).items():
        paths = {q.split('::', 1)[0] for q in route['steps']} | set(route['tests'])
        hit = sorted(paths.intersection(distance))
        if hit:
            routes[rid] = dict(matched=hit, tests=route['tests'], invariants=route['invariants'])
    return json.dumps(dict(profile=name, version=profile['version'], target=target['path'],
                           graph_distance=distance, graph_causes=causes, declared_journeys=routes,
                           tests_executed=False), ensure_ascii=False, indent=2)
