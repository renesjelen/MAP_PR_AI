"""Derive alternate search text from UI strings linked by literal keys."""
import re
from collections import defaultdict

from projectmap.task_tools import _checked, CALLS

TOKEN = re.compile(r"""['"]([.#]?[a-zA-Z_$][\w$-]{2,})['"]""")
DOM = re.compile(r"""(?:class|id)=['"]$""")


def words(s):
    return re.sub(r"([a-z])([A-Z])", r"\1 \2", s).replace("_", " ")


def labels(text):
    localized = re.findall(r"[А-Яа-яЁё][А-Яа-яЁё ,\-]{2,}", text)
    if localized:
        return " ".join(localized)
    # Fall back to multi-word interface text, not raw code or arbitrary tokens.
    return " ".join(re.findall(r"""(?:['">])([\w]{2,}(?:[ -]+[\w]+){1,8})(?=['"<])""", text))


def evidence(g, nodes, paths):
    src = {p: _checked(g, p).split("\n") for p in sorted(paths)
           if g.nodes.get("file:" + p, {}).get("text_sha256")}
    owners = defaultdict(dict)
    for n in nodes:
        if n["path"] in src and n.get("end_line"):
            for line in range(n["line"], min(n["end_line"], len(src[n["path"]])) + 1):
                owners[n["path"]][line] = n
    index = defaultdict(list)
    for p, rows in src.items():
        for number, line in enumerate(rows, 1):
            for m in TOKEN.finditer(line):
                key = m[1]
                if key.startswith((".", "#")):
                    continue
                part = line[max(0, m.start()-60):m.end()+100]
                if DOM.search(line[max(0,m.start()-8):m.start()+1]):
                    part = " ".join(rows[max(0,number-3):number+1])[-560:]
                text = labels(part)
                if text:
                    owner = owners[p].get(number)
                    if owner:
                        index[key].append((owner, text))
    for n in nodes:
        if n["path"] not in src or not n.get("end_line"):
            continue
        keys = []
        for e in g.inc.get(n["id"], ()):
            if e["rel"] not in CALLS or not e.get("line"):
                continue
            path = g.nodes[e["from"]]["path"]
            if path not in src or e["line"] > len(src[path]):
                continue
            row = src[path][e["line"]-1]
            pos = row.find(n["label"])
            if pos >= 0 and re.search(r"\b(case|if|when)\b", row[:pos]):
                keys.extend(TOKEN.findall(row[max(0,pos-85):pos]))
        body = "\n".join(src[n["path"]][n["line"]-1:n["end_line"]])
        keys.extend(k[1:] for k in TOKEN.findall(body) if k.startswith(("#",".")))
        refs = {}
        for key in dict.fromkeys(keys):
            matches = index.get(key, [])
            if len(matches) > 5:
                continue
            for owner, text in matches:
                if owner["id"] != n["id"]:
                    refs[text] = words(owner["label"])
        if refs:
            yield n, list(refs.items())[:3]


def views(g, nodes, paths):
    result = {}
    for node, refs in evidence(g, nodes, paths):
        captions = " ".join(text for text, _ in refs)
        screens = " ".join(screen for _, screen in refs)
        result[node["id"]] = f"{words(node['label'])} {captions} {screens}"
    return result
