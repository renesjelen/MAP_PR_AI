"""Read-only TypeScript SCIP references. Never promote a reference to a call."""
from collections import defaultdict
from urllib.parse import urlsplit, unquote

from .config import load_config
from .freshness import local
from .release import require
from .scip import _range, _read, LIMIT, INVALID, STALE, ENCODINGS, digest
from .task_tools import _checked
from .ts_projection import Projection, codepoint_range, stable_id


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
    matched_text = set()
    document_digests = {}
    projection = Projection(g)
    excluded = set()
    seen_sites = set()
    for doc in index.documents:
        path = doc.relative_path.replace('\\', '/')
        if not path.endswith(('.ts','.tsx','.mts','.cts')):
            continue
        require(path not in seen and 'file:'+path in g.nodes, STALE)
        seen.add(path)
        text = _checked(g, path)
        document_digests[path] = digest(text.encode("utf8"))
        require(not doc.text or doc.text.replace('\r\n','\n') == text.replace('\r\n','\n'), STALE)
        embedded += bool(doc.text)
        if doc.text:
            matched_text.add(path)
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
            require(a*unit <= len(lines[row].encode(codec)) and
                    b*unit <= len(lines[end].encode(codec)) and
                    (row != end or a <= b), INVALID)
            if row != end or a == b:
                continue
            raw = lines[row].encode(codec)
            try:
                name = raw[a*unit:b*unit].decode(codec)
            except UnicodeError as exc:
                raise ValueError(INVALID) from exc
            coordinates = codepoint_range(lines,row,a,b,encoding)
            if coordinates is None:
                raise ValueError(INVALID)
            syntax,node = projection.role(path,coordinates)
            key = (path if occ.symbol.startswith('local ') else '', occ.symbol)
            if occ.symbol_roles & 1:
                ids = nodes[path, row+1, name]
                if syntax!="syntax_unavailable":
                    # Exact identifier definition, not an arbitrary matching word.
                    local = projection.definition(path,node) if syntax=="definition" else None
                    ids = [i for i in ids if local is not None and i==local["target"]]
                definitions[key].append((ids[0], row, a, b, encoding, coordinates) if len(ids)==1 else None)
            else:
                seen_sites.add((path,coordinates))
                if syntax in ("not_identifier","definition"):
                    excluded.add((path,coordinates))
                    continue
                references.add((key, path, row+1, a, b, encoding, coordinates, syntax))
    require(seen, 'No TypeScript documents')
    rows = []
    conflicts = []
    by_site = defaultdict(set)
    for key,path,line,start,end,encoding,coordinates,syntax in references:
        by_site[path,coordinates].add(key)
    for key, path, line, start, end, encoding,coordinates,syntax in sorted(references):
        if len(by_site[path,coordinates])!=1:
            excluded.add((path,coordinates))
            continue
        choices = definitions.get(key, [])
        if len(choices) != 1 or not choices[0]:
            continue
        target, def_row, def_start, def_end, def_encoding, def_coordinates = choices[0]
        target_path = g.nodes[target]['path']
        _, token = projection.role(path,coordinates)
        local = projection.route(path,projection.get(path).name(token),token) if syntax=="call_syntax" else None
        if local is not None and local["target"]!=target:
            conflicts.append({"path":path,"codepoint_range":list(coordinates),
                              "status":"conflict","declared_target":target,"local_target":local["target"]})
            excluded.add((path,coordinates))
            continue
        basis=("scip_and_local_source" if local is not None else "scip_declaration_only")
        rows.append(dict(path=path, line=line, start=start, end=end,
                         position_encoding=encoding, target=target,
                         relation="reference_advisory", status="advisory",
                         syntax_role=syntax,basis=basis,codepoint_range=list(coordinates),
                         source_text_digest=document_digests[path],
                         target_path=target_path, target_text_digest=document_digests[target_path],
                         definition_range=[def_row, def_start, def_end],
                         definition_position_encoding=def_encoding,
                         definition_codepoint_range=list(def_coordinates),
                         source_text_matched=path in matched_text,
                         definition_text_matched=target_path in matched_text))
    external_count=len(rows)
    # A partial index can omit whole documents or the definition of a known
    # source occurrence. Reconcile only explicit local import/definition routes;
    # if SCIP supplied a competing/invalid occurrence, do not erase the conflict.
    joined={(r["path"],tuple(r["codepoint_range"])) for r in rows}
    for path,coordinates,target in projection.local(projection.paths):
        identity=path,coordinates
        if identity in joined or identity in excluded:
            continue
        if identity in seen_sites:
            # At a site with a declared but unresolved target, keep local evidence
            # as a separate candidate, not an asserted agreement.
            basis="local_source_external_unresolved"
        else:
            basis="local_source_only"
        doc=projection.get(path)
        row,a,b=coordinates
        rows.append(dict(path=path,line=row+1,start=a,end=b,position_encoding=3,
            target=target["target"],target_path=target["target_path"],
            target_text_digest=target["target_text_digest"],source_text_digest=digest(doc.text.encode("utf8")),
            definition_range=target["definition_range"],definition_position_encoding=3,
            definition_codepoint_range=target["definition_range"],syntax_role="call_syntax",
            codepoint_range=list(coordinates),relation="reference_advisory",status="advisory",
            basis=basis,source_text_matched=False,definition_text_matched=False))
    rows.sort(key=lambda r:(r["path"],r["codepoint_range"],r["target"]))
    reverse=defaultdict(list)
    forward=defaultdict(list)
    for i,row in enumerate(rows):
        row["reference_id"]=stable_id(row["path"],row["source_text_digest"],row["codepoint_range"],
                                     row["target"],row["target_text_digest"])
        reverse[row["target"]].append(i)
        forward[row["path"]].append(i)
    tool = meta.tool_info
    import re
    label = lambda value: value if re.fullmatch(r"[a-zA-Z0-9._+-]{1,64}", value) else None
    return dict(status='advisory', provider={"kind": "scip", "name": label(tool.name),
                "version": label(tool.version)}, proves_execution=False,
                documents=len(seen), embedded_texts=embedded,
                index_document_coverage={"indexed":len(seen),"visible":len(projection.paths),
                                         "partial":len(seen)<len(projection.paths)},
                external_index_freshness=('embedded_texts_match' if embedded == len(seen) else 'not_fully_verified'),
                unresolved=len(seen_sites)-external_count,
                references=rows, incoming=dict(reverse), outgoing=dict(forward),
                incoming_ids={k:[rows[i]["reference_id"] for i in v] for k,v in reverse.items()},
                outgoing_ids={k:[rows[i]["reference_id"] for i in v] for k,v in forward.items()},
                conflicts=conflicts, ignored_invalid_sites=len(excluded),
                local_coverage=projection.coverage())


def links(root, path):
    from google.protobuf.message import DecodeError
    from .scip_wire import Index
    from .mcp_server import Graph
    g = Graph(root, local(root, load_config(root).graph))
    from .explore import graph_revision
    revision = graph_revision(g, check_disk=True)
    raw = _read(path, LIMIT)
    try:
        index = Index.FromString(raw)
    except DecodeError as exc:
        raise ValueError(INVALID) from exc
    result = decode(g, index)
    require(graph_revision(g, check_disk=True) == revision, STALE)
    return dict(result, index_sha256=digest(raw), graph_revision=revision)
