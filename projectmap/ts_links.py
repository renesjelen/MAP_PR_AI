"""Read-only TypeScript SCIP references. Never promote a reference to a call."""
from collections import defaultdict
from urllib.parse import urlsplit, unquote

from .config import load_config
from .freshness import local
from .release import require
from .scip import _range, _read, LIMIT, INVALID, STALE, ENCODINGS, digest
from .task_tools import _checked


def decode(g, index):
    meta = index.metadata
    uri = urlsplit(meta.project_root)
    require(uri.scheme == 'file' and not uri.netloc and not uri.query and not uri.fragment
            and unquote(uri.path).rstrip('/') == unquote(urlsplit(g.root.as_uri()).path).rstrip('/')
            and meta.version == 0 and 0 < len(index.documents) <= 50000, INVALID)
    nodes = defaultdict(list)
    for n in g.nodes.values():
        if n['kind'] == 'symbol':
            nodes[n['path'], n['line'], n['label']].append(n['id'])
    definitions = defaultdict(list)
    references = set()
    seen = set()
    embedded = 0
    for doc in index.documents:
        path = doc.relative_path.replace('\\', '/')
        if not path.endswith(('.ts','.tsx','.mts','.cts')):
            continue
        require(path not in seen and 'file:'+path in g.nodes, STALE)
        seen.add(path)
        text = _checked(g, path)
        require(not doc.text or doc.text.replace('\r\n','\n') == text.replace('\r\n','\n'), STALE)
        embedded += bool(doc.text)
        encoding = doc.position_encoding
        if not encoding and meta.tool_info.name == 'scip-typescript':
            encoding = 2
        require(encoding in ENCODINGS, INVALID)
        unit = 1 << (encoding-1)
        codec = ENCODINGS[encoding]
        lines = text.split('\n')
        for occ in doc.occurrences:
            if not occ.symbol or occ.symbol_roles & (2|4|64):
                continue
            row, a, end, b = _range(occ)
            require(0 <= row <= end < len(lines) and min(a,b) >= 0, INVALID)
            if row != end:
                continue
            raw = lines[row].encode(codec)
            require(a <= b and b*unit <= len(raw), INVALID)
            name = raw[a*unit:b*unit].decode(codec)
            key = (path if occ.symbol.startswith('local ') else '', occ.symbol)
            if occ.symbol_roles & 1:
                ids = nodes[path, row+1, name]
                definitions[key].append(ids[0] if len(ids)==1 else None)
            else:
                references.add((key, path, row+1, a, b, encoding))
    require(seen, 'No TypeScript documents')
    rows = []
    reverse = defaultdict(list)
    for key, path, line, start, end, encoding in sorted(references):
        choices = definitions.get(key, [])
        if len(choices) != 1 or not choices[0]:
            continue
        target = choices[0]
        reverse[target].append(len(rows))
        rows.append(dict(path=path, line=line, start=start, end=end,
                         position_encoding=encoding, target=target))
    return dict(status='advisory', documents=len(seen), embedded_texts=embedded,
                unresolved=len(references)-len(rows), references=rows, incoming=dict(reverse))


def links(root, path):
    from google.protobuf.message import DecodeError
    from .scip_wire import Index
    from .mcp_server import Graph
    g = Graph(root, local(root, load_config(root).graph))
    raw = _read(path, LIMIT)
    try:
        index = Index.FromString(raw)
    except DecodeError as exc:
        raise ValueError(INVALID) from exc
    return dict(decode(g, index), index_sha256=digest(raw))
