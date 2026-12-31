"""Static registrations for aiohttp.web. Never import or execute the target application."""
from __future__ import annotations

import ast
from .adapters import Adapter
from .graphbuf import file_id, route_id, symbol_id
from .paths import is_test_path

METHODS = {'get', 'post', 'put', 'patch', 'delete', 'head', 'options'}


def registrations(tree):
    aliases = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and stmt.module == 'aiohttp' and stmt.level == 0:
            aliases.update(i.asname or 'web' for i in stmt.names if i.name == 'web')
        elif isinstance(stmt, ast.Import):
            aliases.update(i.asname or i.name for i in stmt.names if i.name == 'aiohttp.web')
    if not aliases:
        return
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        selector = call.func
        if not isinstance(selector.value, (ast.Attribute, ast.Name)) or ast.unparse(selector.value) not in aliases:
            continue
        if selector.attr not in METHODS or len(call.args) < 2:
            continue
        uri, handler = call.args[:2]
        if not isinstance(uri, ast.Constant) or not isinstance(uri.value, str) or not uri.value.startswith('/'):
            continue
        if isinstance(handler, ast.Name):
            target = handler.id
        elif (isinstance(handler, ast.Attribute) and isinstance(handler.value, ast.Name)
              and handler.value.id in ('self', 'cls')):
            scope = call
            while scope in parents and not isinstance(scope, ast.ClassDef):
                scope = parents[scope]
            if not isinstance(scope, ast.ClassDef):
                continue
            target = scope.name + '.' + handler.attr
        else:
            continue
        yield selector.attr.upper(), uri.value, target, call.lineno


def _routes(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return
    yield from registrations(tree)


def run(ctx):
    linked = 0
    for path in ctx.paths('.py'):
        if is_test_path(path):
            continue
        text = ctx.text(path)
        if not text or 'aiohttp' not in text:
            continue
        routes = ctx.scan('aiohttp', path, (str, str, str, int), lambda: _routes(text))
        for method, url, target, number in routes:
            handler = symbol_id(path, target)
            if handler not in ctx.nodes:
                continue
            ident = route_id(method, url)
            if ident in ctx.nodes:
                ident += f' [{path}:{number}]'
            rid = ctx.add_node(ident, 'route', f'{method} {url}', path, number,
                               sub=method, handler=target, framework='aiohttp')
            ctx.edges.add(file_id(path), rid, 'declares', number)
            ctx.edges.add(rid, handler, 'handles', number, how='aiohttp')
            linked += 1
    ctx.notes.append(f'aiohttp: статических регистраций {linked}')


ADAPTER = Adapter('aiohttp', 'Маршруты aiohttp.web', lambda ctx: ctx.imports_stack('aiohttp'), run)
