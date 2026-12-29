"""Independent candidate retrieval from callable names, callers and source."""
import numpy as np

from projectmap.intent import words
from projectmap.task_tools import _checked, CALLS


def representations(g, nodes):
    sources = {}
    names, context = [], []
    for node in nodes:
        path = node["path"]
        if path not in sources:
            sources[path] = _checked(g, path).encode("utf8")
        start, end = node.get("span", (0, 0))
        body = sources[path][start:end].decode("utf8")
        callers = dict.fromkeys(words(g.nodes[e["from"]]["label"])
                                for e in g.inc.get(node["id"], ()) if e["rel"] in CALLS)
        name = words(node["label"])
        names.append(name)
        context.append(f"{name} {' '.join(callers)[:400]} {body[:800]}")
    return names + context


def expand(g, nodes, best, protected, eligible, similarities):
    """Allow only corroborated structural hits to compete for slots four and five."""
    names, context = np.split(similarities, 2)
    def shortlist(scores):
        return [i for i in np.argsort(-scores, kind="stable") if nodes[i]["path"] in eligible][:5]

    by_name = set(shortlist(names))
    by_context = shortlist(context)
    head = {nodes[i]["id"] for i in best[:3]}
    def links(i):
        key = nodes[i]["id"]
        return len(head & {e[other] for edges, other in ((g.inc, "from"), (g.out, "to"))
                           for e in edges.get(key, ()) if e["rel"] in CALLS})

    # Keep existing UI matches and any agreement between old and new retrieval.
    free = [i for i in (4, 3) if best[i] not in protected and best[i] not in by_context]
    extra = [i for i in by_context if i not in best and (i in by_name or links(i))]
    result = list(best)
    selected = sorted(extra, key=links, reverse=True)[:len(free)]
    for slot, i in zip(sorted(free[:len(selected)]), selected):
        result[slot] = i
    return result
