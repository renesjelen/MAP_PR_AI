"""One-hop summaries. Only the original descriptions can supply neighbor text."""
import json
from functools import partial

from projectmap.descriptions import fresh, generate, inputs
from projectmap.task_tools import CALLS, digest

CACHE = "neighbors.json"


def peers(g, key, summaries, incoming):
    links, field = (g.inc, "from") if incoming else (g.out, "to")
    choices = {}
    for edge in links.get(key, ()):
        if edge["rel"] not in CALLS:
            continue
        other = edge[field]
        if other == key or other not in summaries:
            continue
        # Prefer resolved edges and specific functions over high-degree hubs.
        degree = len(g.inc.get(other, ())) + len(g.out.get(other, ()))
        weight = (edge.get("how") == "unique", degree, other)
        choices[other] = min(weight, choices.get(other, weight))
    return [{"function": g.nodes[k]["label"], "description": summaries[k][:240]}
            for k in sorted(choices, key=choices.get)[:3]]


def entries(g, nodes, *, model):
    summaries = fresh(g, nodes, model)
    if any(n["id"] not in summaries for n in nodes):
        raise ValueError("Нужны актуальные исходные описания")
    for key, fingerprint, prompt in inputs(g, nodes):
        context = {"called_by": peers(g, key, summaries, True),
                   "invokes": peers(g, key, summaries, False)}
        if not any(context.values()):
            continue
        value = json.loads(prompt)
        value["neighbor_context"] = context
        enriched = json.dumps(value, ensure_ascii=False)
        yield key, digest(fingerprint + enriched), enriched


def build(g, model, paths, **options):
    return generate(g, model, paths, filename=CACHE, entries=partial(entries, model=model), **options)

def adjust(best, original, contextual):
    """Keep the leader. Require four-way agreement for a new hit in the tail."""
    import numpy as np
    if len(best) != 5:
        return best
    plain, named = np.asarray(contextual)
    views = np.asarray([*original, plain, named])
    if not np.isfinite(views[:, best]).all() or np.isnan(views).any() or np.isposinf(views).any():
        return best
    order = list(best)
    leaders = np.argmax(views, axis=1)
    new = leaders[0]
    if new not in best and np.all(leaders == new):
        seconds = np.partition(views, -2, axis=1)[:, -2]
        gaps = views[:, new] - seconds
        if np.all(gaps > 0) and np.all(gaps[2:] >= .02):
            slot = min((4, 3), key=lambda k: plain[best[k]] + named[best[k]])
            order[slot] = new
    # Stable ties preserve the previous ordering. Never score a replacement for #1.
    order[1:] = sorted(order[1:], key=lambda i: -float(views[:, i].mean()))
    return order


class NeighborSearch:
    """Use cached direct-neighbor descriptions only after the previous top five fit."""
    def __init__(self, model):
        self.model = model
        self.graph = self.stamp = None

    def apply(self, g, nodes, vectors, query, best, indexes, baseline, control=False, rerank=None):
        import numpy as np
        import sqlite3
        from projectmap.descriptions import cache_path
        from projectmap.intent import words

        if control:
            return adjust(best, baseline, baseline)
        try:
            stamp = tuple(cache_path(g.root, file).stat().st_mtime_ns
                          for file in ("descriptions.json", CACHE))
            if self.graph is not g.data or self.stamp != stamp:
                data = fresh(g, nodes, self.model, filename=CACHE, entries=partial(entries, model=self.model))
                original = fresh(g, nodes, self.model)
                for n in nodes:
                    key = n["id"]
                    if key not in data:
                        if peers(g, key, original, True) or peers(g, key, original, False):
                            return best
                        data[key] = original[key]
                self.data = data
                self.graph, self.stamp = g.data, stamp
            texts = [self.data[nodes[i]["id"]] for i in indexes]
            named = [words(nodes[i]["label"]) + " " + text for i,text in zip(indexes,texts)]
            matrix = vectors.vectors([query] + texts + named)
            scores = np.full((2, len(nodes)), -np.inf)
            scores[:, indexes] = (matrix[1:] @ matrix[0]).reshape(2, -1)
            order = adjust(best, baseline, scores)
            return rerank(order, scores, self.data) if rerank else order
        except (OSError, KeyError, ValueError, sqlite3.Error):
            return best
