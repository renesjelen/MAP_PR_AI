"""Offline ranking for a question without a known symbol. No model or task dictionary."""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

_BOUNDARY = re.compile(r"(?<=[a-zа-я0-9])(?=[A-ZА-Я])|(?<=[A-ZА-Я])(?=[A-ZА-Я][a-zа-я])")
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_STOP = frozenset("""the for that with this from why does are did when who what which how can
where there have into all and will its use using should after before given
как где что это кто или для при когда какой какая какие можно есть почему перед после
который всех этот текущее если чем чтобы нужно без""".split())


def tokens(text):
    """Fold common inflections only in search. Exact identifier lookup stays separate."""
    for word in _TOKEN.findall(_BOUNDARY.sub(" ", text).casefold().replace("ё", "е")):
        if len(word) < 3 or word in _STOP:
            continue
        if word.isascii():
            if len(word) >= 5 and word.endswith("ies"):
                word = word[:-3] + "y"
            elif len(word) >= 5 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
                word = word[:-1]
            if len(word) >= 6 and word.endswith("ing"):
                word = word[:-3]
            elif len(word) >= 6 and word.endswith("ed"):
                word = word[:-2]
            if len(word) >= 5 and word.endswith("e"):
                word = word[:-1]
        elif re.fullmatch("[а-я]+", word) and len(word) > 4:
            word = word[:5]
        yield word


def _sample(node, rows):
    start = node["line"] - 1
    end = min(node.get("end_line") or start + 1, len(rows))
    if not 0 <= start < end:
        return ()
    # Inspect the start and end even in a long handler (errors near return).
    body = rows[start:end] if end - start <= 80 else rows[start:start+48] + rows[end-32:end]
    sample = "\n".join(line[:400] for line in body)
    if len(sample) > 8000:
        sample = sample[:5000] + "\n" + sample[-3000:]
    return tuple(tuple(tokens(line)) for line in sample.splitlines() if line.strip())


def _neighbors(lines, pairs, matched):
    """Additional evidence for ordered words in the same short phrase."""
    if len(matched) < 2:
        return set()
    return {(a, b) for line in lines for i, a in enumerate(line) if a in matched
            for b in line[i+1:i+5] if (a, b) in pairs}


def rank(g, query, checked, details=None):
    """Only reuse tokenization in this graph. Recheck each source against its digest."""
    terms = list(dict.fromkeys(tokens(query)))
    words = set(terms)
    pairs = set(zip(terms, terms[1:]))
    if not words:
        return [], {}, False
    by_path = defaultdict(list)
    for n in g.nodes.values():
        if n["kind"] == "symbol" and n.get("line"):
            by_path[n["path"]].append(n)
    if getattr(g, "_lexical_nodes", None) is not g.nodes:
        g._lexical_nodes = g.nodes
        g._lexical_cache = {}
        g._lexical_size = 0
    hits, frequency, path_frequency = [], Counter(), Counter()
    count, stale = 0, False
    for path, nodes in by_path.items():
        meta = g.nodes.get("file:" + path, {})
        if not meta.get("text_sha256"):
            continue
        try:
            text = checked(g, path)
        except ValueError:
            stale = True
            continue
        rows = None
        file_terms = words.intersection(tokens(path))
        for node in nodes:
            count += 1
            key = node["id"].split(":", 1)[1]
            data = g._lexical_cache.get(key)
            if data is None:
                if rows is None:
                    rows = text.split("\n")
                lines = _sample(node, rows)
                title = " ".join((node.get("doc", ""), *node.get("keywords", ())))
                data = (set(tokens(node["label"])), set(tokens(title)),
                        {term for line in lines for term in line}, lines)
                size = 8 + sum(map(len, lines)) + len(data[1])
                if size + g._lexical_size <= 300000:
                    g._lexical_cache[key] = data
                    g._lexical_size += size
            names, title, code, lines = data
            doc = words & title
            matched = (words & names) | doc | (words & code)
            # A discriminating saved path may not be repeated in the body.
            # Keep its evidence separate from identifier and source evidence.
            path_frequency.update(file_terms)
            if matched or file_terms:
                frequency.update(matched)
                near = _neighbors(lines, pairs, matched)
                hits.append((key, node, names, doc, file_terms, matched, near))
    scores, reasons, context, legacy = [], {}, {}, []
    for key, node, names, doc, files, matched, near in hits:
        score = 0
        for word in sorted(matched):
            importance = 1 + math.log((count + 1) / (frequency[word] + 1))
            weight = 4.0 if word in names else 2.2 if word in doc else 1.0
            score += importance * (weight + 0.3 * (word in files))
        # Preserve established ranking when lexical evidence has a unique
        # leading candidate. Use path and graph context to break real ties or
        # recover a query that has no lexical hits, not to perturb a clear one.
        baseline = score * (1 + 0.55 * len(words & names) / max(1, len(names)))
        baseline *= 1 + 0.6 * len(matched) / len(words)
        if not (words & names or doc):
            baseline *= 1 + min(1.0, 0.65 * len(near))
        if node.get("sub") in ("class", "module", "constant"):
            baseline *= 0.52
        if matched:
            legacy.append((-baseline,key))
        path_only = files - matched
        for word in sorted(path_only):
            importance = 1 + math.log((count + 1) / (path_frequency[word] + 1))
            score += 2.4 * importance
        score *= 1 + 0.55 * len(words & names) / max(1, len(names))
        score *= 1 + 0.6 * len(matched | files) / len(words)
        # A phrase in a docstring is already rewarded by its title weight.
        if not (words & names or doc):
            score *= 1 + min(1.0, 0.65 * len(near))
        if node.get("sub") in ("class", "module", "constant"):
            score *= 0.52
        context[node['id']] = (score, key, matched | files, files)
        if details is not None:
            details[key] = (set(names), set(matched), set(files))
        evidence = []
        if words & names:
            evidence.append("имя")
        if doc:
            evidence.append("описание")
        if near:
            evidence.append("фраза в коде")
        elif matched - doc - names:
            evidence.append("код")
        if path_only:
            evidence.append("путь файла")
        reasons[key] = ", ".join(evidence)
    legacy.sort()
    if legacy and (len(legacy)==1 or abs(legacy[0][0]-legacy[1][0])>1e-9):
        return legacy, reasons, stale
    # Reward a real, visible direct call to/from a matching path. This is
    # ranking only: a candidate does not become a confirmed source target.
    for ident,(score,key,matched,files) in context.items():
        linked = 0.0
        for incoming, edges in ((False,g.out.get(ident,())),(True,g.inc.get(ident,()))):
            for edge in edges:
                if edge.get('rel') != 'calls' or edge.get('how') in ('unique','url_only'):
                    continue
                other = context.get(edge['from' if incoming else 'to'])
                if other and other[3] - matched:
                    linked = max(linked, min(score * 0.35, other[0] * 0.25))
        if linked:
            reasons[key] += (", " if reasons[key] else "") + "связь с совпавшим путём"
        scores.append((-(score + linked),key))
    return sorted(scores), reasons, stale
