"""Адаптер связи экрана с сервером: обращения скриптов к адресам API (`calls_api`) и шаблоны, которые отдаёт серверный код (`renders`).

Адрес берётся из первого аргумента `fetch(...)`, `api(...)`, `apiJson(...)`, `X.api(...)`, `axios.get(...)`, `$.post(...)`: строка, шаблонная
строка (`${id}` -> `{}`) или конкатенация (`'/p/' + id + '/x'`). Он сопоставляется с узлами `route` по шаблону пути; если метод назван рядом
(`method: 'POST'`, `axios.post`), берётся только он. Серверный код, возвращающий шаблон (`TemplateResponse`, `render_template`), связан с файлом
шаблона связью `renders`.
"""

from __future__ import annotations

import ast
from collections import defaultdict
import re

from projectmap.adapters import Adapter, AdapterContext
from projectmap.graphbuf import file_id, symbol_id
from projectmap.paths import is_test_path

WEB_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".html", ".htm")
CALL_HEAD = re.compile(r"(?:\bfetch|\b(?:[A-Za-z_$][\w$]*\.)?api(?:Json|Fetch|Request)?|\baxios(?:\.(?P<axios>get|post|put|delete|patch))?"
                       r"|\$\.(?P<jq>get|post|getJSON|ajax))\s*\(")
METHOD_HINT = re.compile(r"method\s*:\s*['\"](GET|POST|PUT|PATCH|DELETE)['\"]", re.I)
RENDERS = re.compile(r"(?:TemplateResponse|render_template|render_to_string|get_template)\(\s*(?:request\s*,\s*)?(?:name\s*=\s*)?['\"]([\w./\-]+\.(?:html|htm|jinja|j2))['\"]")
TEMPLATE_EXPRESSION = re.compile(r"\$\{[^}]*\}|\{\{.*?\}\}|\{[^}/]*\}")


def normalize_url(url: str) -> str:
    """`/p/18/x?y=1`, `/p/{id}/x`, `/p/${id}/x` — один шаблон `/p/{}/x`."""
    url = url.split("?", 1)[0]
    url = TEMPLATE_EXPRESSION.sub("{}", url)
    url = re.sub(r"/\d+(?=/|$)", "/{}", url)
    return url.rstrip("/") or "/"


def _argument(text: str, start: int) -> str:
    """Текст первого аргумента вызова: от позиции после `(` до запятой или закрывающей скобки верхнего уровня."""
    depth, quote, i = 0, "", start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        i += 1
    return text[start:i].strip()


def _call_text(text: str, start: int) -> str:
    """Весь текст вызова: от позиции после `(` до парной закрывающей скобки."""
    depth, quote, i = 0, "", start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        i += 1
    return text[start:i]


def _url_of(argument: str) -> str | None:
    """Адрес из аргумента: строка, шаблонная строка или конкатенация; неизвестные части становятся `{}`."""
    parts = re.split(r"\+(?=(?:[^'\"`]*['\"`][^'\"`]*['\"`])*[^'\"`]*$)", argument)
    built = ""
    for part in parts:
        part = part.strip()
        if len(part) >= 2 and part[0] == part[-1] and part[0] in "'\"`":
            built += part[1:-1]
        else:
            built += "{}"
    return built if built.startswith("/") else None


def _test_calls(text: str):
    """Only real Python calls, never examples in comments or strings."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        method = call.func.attr
        if method not in ('get', 'post', 'put', 'patch', 'delete', 'head', 'options'):
            continue
        arg = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == 'url'), None)
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            url = arg.value
        elif isinstance(arg, ast.JoinedStr):
            url = ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in arg.values)
        else:
            continue
        if url.startswith('/'):
            yield method.upper(), url, call.lineno


def _http_tests(ctx: AdapterContext, routes: dict[str, list[dict]]) -> int:
    """An ambiguous destination is a review candidate, never a coverage edge."""
    handlers = defaultdict(set)
    for edge in ctx.edges.items.values():
        if edge['rel'] == 'handles':
            handlers[edge['from']].add(edge['to'])
    count = 0
    for path in ctx.paths(".py"):
        if not is_test_path(path) or not routes:
            continue
        text = ctx.text(path)
        if not text:
            continue
        for method, url, line in _test_calls(text):
            candidates = routes.get(normalize_url(url)) or routes.get(normalize_url("/api" + url)) or []
            chosen = [node for node in candidates if node["sub"] == method]
            if not chosen:
                continue
            owner = ctx.owner_of(path, line)
            targets = handlers[chosen[0]['id']]
            if len(chosen) == 1 and len(targets) == 1:
                ctx.edges.add(owner, next(iter(targets)), 'covers', line, how='http')
                count += 1
            else:
                for route in chosen:
                    route.setdefault('http_test_candidates', []).append(dict(test=owner, line=line))
    return count


def http_review(graph: dict, limit: int = 5) -> dict:
    """Bound the orientation payload. Keep all sites on their route nodes."""
    by_key = defaultdict(list)
    for n in graph['nodes']:
        if n.get('kind') == 'route':
            method, _, url = n['label'].partition(' ')
            by_key[(method, normalize_url(url))].append(n)
    groups = []
    sites = set()
    for (method, path), rows in sorted(by_key.items()):
        if len(rows) == 1 and not rows[0].get('http_test_candidates'):
            continue
        tests = sorted({(x['test'], x['line']) for n in rows for x in n.get('http_test_candidates', [])})
        sites.update(tests)
        groups.append(dict(method=method, path=path, declarations=len(rows),
                           handlers=[dict(path=n.get('path'), line=n.get('line'), name=n.get('handler'))
                                     for n in rows[:6]],
                           test_sites=len(tests), examples=[dict(test=t, line=i) for t, i in tests[:3]]))
    groups.sort(key=lambda r: -r['test_sites'])
    result = dict(groups=len(groups), test_sites=len(sites), examples=groups[:limit])
    if groups:
        result['action'] = 'Сверить сервис, порядок маршрутов и тип ответа. Спорные запросы не засчитаны как покрытие обработчика.'
    return result


def _applies(ctx: AdapterContext) -> bool:
    return any(n["kind"] == "route" for n in ctx.nodes.values()) or any(p.endswith(".py") for p in ctx.facts)


def _run(ctx: AdapterContext) -> None:
    routes: dict[str, list[dict]] = {}
    for node in ctx.nodes.values():
        if node["kind"] == "route":
            routes.setdefault(normalize_url(node["label"].split(" ", 1)[1]), []).append(node)
    linked = 0
    for path in ctx.paths(*WEB_SUFFIXES):
        text = ctx.text(path)
        if not text or not routes:
            continue
        for match in CALL_HEAD.finditer(text):
            url = _url_of(_argument(text, match.end()))
            if not url:
                continue
            key = normalize_url(url)
            candidates = routes.get(key) or routes.get(normalize_url("/api" + url)) or []
            hint = (match.group("axios") or match.group("jq") or "").upper()
            hinted = METHOD_HINT.search(_call_text(text, match.end()))
            method = hint if hint in ("GET", "POST", "PUT", "PATCH", "DELETE") else (hinted.group(1).upper() if hinted else "")
            chosen = [r for r in candidates if r["sub"] == method] if method else candidates
            line = text.count("\n", 0, match.start()) + 1
            for route in chosen or []:
                ctx.edges.add(ctx.owner_of(path, line), route["id"], "calls_api", line,
                              how="http_method" if method and len(chosen)==1 else "url_only")
                linked += 1
    covered = _http_tests(ctx, routes)
    rendered = 0
    for path in ctx.paths(".py"):
        text = ctx.text(path)
        if not text or "template" not in text.lower():
            continue
        for match in RENDERS.finditer(text):
            files = ctx.resolver.index.find_suffix(match.group(1))
            if len(files) == 1:
                line = text.count("\n", 0, match.start()) + 1
                ctx.edges.add(ctx.owner_of(path, line), file_id(files[0]), "renders", line)
                rendered += 1
    ctx.notes.append(f"экран → API: обращений {linked}; шаблонов, которые отдаёт сервер: {rendered}; тесты, ходящие в роуты: {covered}")


ADAPTER = Adapter("web", "Экран → API и шаблоны", _applies, _run)
