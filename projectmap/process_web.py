"""Local HTTP entry hints. Do not execute templates or copy request data into the map."""
import hashlib
import re
from collections import defaultdict

from . import grammars
from .graphbuf import read_text
from .lang_html import _Page, neutralize_template_syntax
from .paths import is_test_path

PARAM = re.compile(r'\{[A-Za-z_]\w*(?::\w+)?\}')
EXPRESSION = re.compile(r'\$\{[^{}\n]+\}|\{\{[^{}\n]+\}\}')
IDENT = re.compile(r'[A-Za-z_$][\w$.-]{0,95}')
METHOD = {'GET', 'POST', 'PATCH', 'PUT', 'DELETE', 'HEAD', 'OPTIONS'}


def matches(pattern, value):
    """Match literal segments exactly. A placeholder is not a wildcard across slashes."""
    a, b = pattern.split('/'), value.split('/')
    return len(a) == len(b) and all(x == y or (y and PARAM.fullmatch(x)) for x, y in zip(a, b))


class Page(_Page):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == 'a' and (v := dict(attrs).get('href')):
            self.links.append((self.getpos()[0], v))


def walk(root):
    stack = [root]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.named_children))


def field(n, key):
    return n.child_by_field_name(key) if n is not None else None


def text(n):
    return n.text.decode('utf8', 'replace') if n is not None else ''


def string(n):
    if n is not None and n.type in ('string', 'template_string') and not n.has_error:
        return text(n)[1:-1]
    return ''


def selector(node):
    if not node or node.type != 'call_expression':
        return None
    function = text(field(node, 'function'))
    args = field(node, 'arguments')
    if not args or not args.named_children:
        return None
    value = string(args.named_children[0])
    if function == 'document.querySelector' and value.startswith('#'):
        value = value[1:]
    elif function != 'document.getElementById':
        return None
    return value if re.fullmatch(r'[\w:-]{1,100}', value) else None


def event(call, bindings, start):
    # Only an enclosing inline listener is evidence. Never take the nearest preceding click.
    node = call.parent
    while node:
        if node.type == 'call_expression':
            fn = field(node, 'function')
            if text(field(fn, 'property')) == 'addEventListener':
                receiver = field(fn, 'object')
                args = field(node, 'arguments').named_children
                if len(args) < 2 or not (args[1].start_byte <= call.start_byte < args[1].end_byte):
                    return {}
                kind = string(args[0])
                if not IDENT.fullmatch(kind):
                    return {}
                result = dict(event=kind, event_line=start+node.start_point[0])
                control = selector(receiver)
                if control:
                    result.update(control=control, binding_line=result['event_line'])
                else:
                    options = bindings.get(text(receiver), [])
                    if len(options) == 1 and options[0][0] and options[0][1] < node.start_byte:
                        result.update(control=options[0][0], binding_line=options[0][2])
                return result
        node = node.parent
    return {}


def requests(tree, start):
    bindings = defaultdict(list)
    calls = []
    for node in walk(tree.root_node):
        line = start + node.start_point[0]
        if node.type == 'variable_declarator':
            bindings[text(field(node, 'name'))].append((selector(field(node, 'value')),node.start_byte,line))
        elif node.type == 'assignment_expression':
            left = field(node, 'left')
            if text(field(left, 'property')) == 'href':
                val = string(field(node, 'right'))
                if val:
                    yield 'GET', val, dict(line=line, via='href_assignment')
            elif left and left.type == 'identifier':
                bindings[text(left)].append((None,node.start_byte,line))
        elif node.type == 'call_expression':
            calls.append(node)
    for node in calls:
        fn = text(field(node, 'function'))
        args = field(node, 'arguments')
        if not args or not args.named_children or node.has_error:
            continue
        args = args.named_children
        url = string(args[0])
        if fn.startswith('axios.') and fn[6:].upper() in METHOD:
            method = fn[6:].upper()
        elif re.fullmatch(r'(?:window\.)?fetch|(?:[\w$]+\.)?api(?:Json|Fetch|Request)?', fn):
            method = 'GET' if fn in ('fetch', 'window.fetch') else ''
            if len(args) > 1:
                if args[1].type != 'object':
                    continue
                props = args[1].named_children
                if any(p.type not in ('pair','comment') or
                       (p.type == 'pair' and field(p,'key').type == 'computed_property_name') for p in props):
                    continue
                for p in props:
                    if text(field(p,'key')).strip("'\"") == 'method':
                        method = string(field(p,'value')).upper()
        else:
            continue
        if method not in METHOD:
            continue
        ev = dict(via=fn, line=start+node.start_point[0], **event(node,bindings,start))
        if not url or (not url.startswith('/') and EXPRESSION.search(url)):
            # Dynamic addresses are not evidence of any route, even if a prefix matches.
            yield method, None, ev
        elif url.startswith('/'):
            yield method, url, ev


def collect(root, files, contracts):
    by_method = defaultdict(list)
    for route in contracts:
        method, _, url = route['endpoint'].partition(' ')
        by_method[method].append((url,route['id']))
    hits, gaps = defaultdict(list), []
    if not contracts:
        return hits, gaps

    def add(method, raw, evidence):
        if not raw.startswith('/') or raw.startswith('//'):
            return
        path = re.split('[?#]', EXPRESSION.sub('{}',raw),1)[0]
        if re.search(r'[{}]', path.replace('{}','')) or '\\' in path:
            return
        targets = [rid for pattern,rid in by_method[method] if matches(pattern,path)]
        for rid in targets:
            if len(hits[rid]) < 65:
                hits[rid].append(dict(evidence, path=p, candidates=len(targets),
                                      basis='method_path_candidate', inferred=True))

    parsers = {}
    for p, meta in sorted(files.items()):
        ext = p.rsplit('.',1)[-1].lower()
        if ext not in ('html','htm','js','jsx','mjs','ts','tsx') or is_test_path(p):
            continue
        src = root / p
        if src.resolve()!=src or not src.is_relative_to(root):
            raise ValueError('unsafe path')
        data = read_text(root,p)
        if data is None:
            gaps.append(p)
            continue
        if meta.get('text_sha256') and hashlib.sha256(data.encode('utf8')).hexdigest()!=meta['text_sha256']:
            raise ValueError('Файл изменился во время разбора интерфейса')
        chunks = [(1,data)]
        if ext in ('html','htm'):
            page = Page()
            try:
                page.feed(data)
                page.close()
            except (ValueError, AssertionError, RecursionError):
                gaps.append(p)
                continue
            for line, href in page.links:
                add('GET',href,dict(line=line, via='anchor'))
            chunks = page.scripts
        lang = {'ts':'typescript','tsx':'tsx'}.get(ext,'javascript')
        for start, code in chunks:
            if not code.strip():
                continue
            if lang not in parsers:
                try:
                    parsers[lang] = grammars.parser_for(root,lang) if lang in grammars.downloaded(root) else None
                except (ImportError, grammars.GrammarUnavailable):
                    parsers[lang] = None
            if parsers[lang] is None:
                gaps.append(p)
                break
            if ext in ('html','htm'):
                code = neutralize_template_syntax(code)
            tree = parsers[lang].parse(code.encode('utf8'))
            if tree.root_node.has_error:
                gaps.append(p)
            for method, url, ev in requests(tree,start):
                if url is None:
                    gaps.append(p)
                else:
                    add(method,url,ev)
    return hits, sorted(set(gaps))
