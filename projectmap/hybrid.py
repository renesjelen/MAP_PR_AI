"""Opt-in local semantic retrieval. No service is contacted by the default server."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from urllib.request import build_opener, ProxyHandler, Request, HTTPRedirectHandler

import numpy as np

from projectmap.budget import counter
from projectmap.task_tools import _key, _text, digest, task_context, CALLS


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class LocalVectors:
    """SQLite stores only content keys and vectors. The model digest namespaces keys."""
    def __init__(self, root, model):
        self.root, self.model = root, model
        self.http = build_opener(ProxyHandler({}), LocalOnly())

    def request(self, method, data=None):
        if os.getenv("PROJECTMAP_NO_MODELS")=="1":
            raise OSError("Local model requests disabled for this process")
        body = json.dumps(data).encode() if data else None
        req = Request("http://127.0.0.1:11434/api/" + method, body, {"Content-Type": "application/json"})
        with self.http.open(req, timeout=60 if body else 3) as r:
            return json.load(r)

    def vectors(self, texts):
        models = self.request("tags")["models"]
        rev = next((m["digest"] for m in models if m["name"].lower() == self.model.lower()), None)
        if not rev:
            raise OSError("Модель не загружена")
        keys = [digest(rev + "\0" + t) for t in texts]
        folder = self.root / ".projectmap/out"
        if not folder.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Каталог кеша вне проекта")
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "vectors.sqlite3"
        if path.is_symlink():
            raise ValueError("Ссылка вместо кеша")
        with closing(sqlite3.connect(path, timeout=10)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS embeddings (k TEXT PRIMARY KEY, v BLOB NOT NULL)")
            found = {}
            pending = dict(zip(keys, texts))
            # Batch cache reads while staying below SQLite's parameter limit.
            unique = list(pending)
            for start in range(0, len(unique), 500):
                batch = unique[start:start+500]
                params = ",".join("?" for _ in batch)
                for key, blob in db.execute(f"SELECT k,v FROM embeddings WHERE k IN ({params})", batch):
                    found[key] = np.frombuffer(blob, dtype="<f4")
                    del pending[key]
            items = list(pending)
            for i in range(0, len(items), 16):
                batch = items[i:i+16]
                data = self.request("embed", {"model": self.model, "input": [pending[k] for k in batch]})
                with db:
                    for key, values in zip(batch, data["embeddings"], strict=True):
                        v = np.asarray(values, dtype="<f4")
                        if v.ndim != 1 or not np.isfinite(v).all() or not np.linalg.norm(v):
                            raise ValueError("Некорректный вектор")
                        found[key] = v / np.linalg.norm(v)
                        db.execute("INSERT OR REPLACE INTO embeddings VALUES (?,?)", (key, found[key].tobytes()))
            return np.stack([found[k] for k in keys])


def rank(g, nodes, scores):
    """Two personalized graph steps over callers and callees, discounting hubs."""
    index = {n["id"]: i for i, n in enumerate(nodes)}
    links = defaultdict(list)
    for edge in g.data["edges"]:
        a, b = index.get(edge["from"]), index.get(edge["to"])
        if a is None or b is None or a == b or edge["rel"] not in CALLS:
            continue
        weight = .6 if edge.get("how") == "unique" else 1.
        links[a].append((b, weight))
        links[b].append((a, weight))
    seed = np.maximum(0, scores - np.percentile(scores, 85))
    state = seed.copy()
    for _ in range(2):
        nxt = np.zeros_like(seed)
        for i, neighbors in links.items():
            total = sum(w for _, w in neighbors)
            for j, weight in neighbors:
                nxt[j] += state[i] * weight / (total * len(links[j]) ** .5)
        state = .7 * seed + .3 * nxt
    return scores + (state - .7 * seed)


def merge_views(scores, alternate):
    """Preserve the three strongest code matches. Reorder only the remaining candidates."""
    order = np.argsort(-scores, kind="stable")
    head, tail = order[:3], order[3:]
    combined = np.maximum(scores, alternate)
    return np.concatenate((head, tail[np.argsort(-combined[tail], kind="stable")]))


class Hybrid:
    def __init__(self, vectors, passages, paths, secondary=(), aliases=(), ui=False, reranker=None, candidates=False,
                 summaries=None):
        self.vectors = vectors
        self.passages = passages
        self.paths = paths
        self.secondary = set(secondary)
        self.aliases = set(aliases)
        self.ui = ui
        self.reranker = reranker
        self.candidates = candidates
        self.summaries = summaries
        self._candidate_graph = None
        self._ui_graph = None
        self._ui_views = {}

    def semantic_search(self, g, args):
        rows = list(self.passages())
        if not args["query"].strip():
            raise ValueError("Пустой запрос")
        if not rows:
            return "Документов нет"
        m = self.vectors.vectors([args["query"]] + [r[1] for r in rows])
        order = np.argsort(-(m[1:] @ m[0]), kind="stable")
        return "\n".join(f"{rows[i][0]} {rows[i][1][:200]}" for i in order[:args.get("limit", 2)])

    def code(self, g):
        sources = {}
        for n in g.nodes.values():
            if n["kind"] != "symbol" or n["path"] not in self.paths or not n.get("span"):
                continue
            path = n["path"]
            if path not in sources:
                text = _text(g, path)
                if text is None or digest(text) != g.nodes["file:" + path].get("text_sha256"):
                    raise ValueError("Обновите индекс: " + path)
                sources[path] = text.encode("utf8")
            name = re.sub(r"([a-z])([A-Z])", r"\1 \2", n["label"])
            a, b = n.get("span", (0, 0))
            body = sources[path][a:b].decode("utf8")
            labels = " ".join(re.findall(r"[А-Яа-яЁё][А-Яа-яЁё ,\-]{2,}", body))
            yield n, f"{name} {path} {n.get('doc','')} {labels[:480]} {body[:220]}"

    def task(self, g, args, *, verification=False):
        query = args["query"].strip()
        if not query:
            raise ValueError("Пустой запрос")
        if not verification and (args.get("view")=="action" or "since" in args or "offset" in args):
            return task_context(g, args)
        if args.get("mode") == "lexical" or any(query in (_key(n), n["label"]) for n in g.nodes.values()
                                                 if n["kind"] in ("file", "symbol")):
            if verification:
                from .task_tools import resolve
                node = resolve(g, query)
                return [node] if node.get("span") and node["kind"] == "symbol" else []
            return task_context(g, args)
        budget = min(8192, max(64, int(args.get("max_tokens", 500))))
        count = counter(g.root)
        pairs = list(self.code(g))
        if not pairs:
            return [] if verification else task_context(g, args)
        docs = list(self.passages())
        nodes = [n for n, _ in pairs]
        alternate = any(term in query.lower() for term in self.secondary | self.aliases)
        views = {}
        if self.ui and args.get("mode") != "baseline":
            from projectmap.intent import views as ui_views
            eligible = self.secondary if alternate else set(self.paths) - self.secondary
            # code() already checked every source digest. Graph.reload() replaces data.
            if self._ui_graph is not g.data:
                self._ui_graph = g.data
                self._ui_views.clear()
            scope = frozenset(eligible)
            if scope not in self._ui_views:
                self._ui_views[scope] = ui_views(g, nodes, eligible)
            views = self._ui_views[scope]
        try:
            m = self.vectors.vectors([query] + [t for _, t in pairs] + [t for _, t in docs] + list(views.values()))
        except (OSError, ValueError, KeyError, sqlite3.Error):
            if verification:
                raise ValueError("Для проверки задачи нужна доступная BGE-M3")
            prefix = "Без BGE-M3\n"
            result = prefix + task_context(g, {**args, "max_tokens": budget-count(prefix)})
            return result if count(result) <= budget else prefix.strip()
        scores = m[1:1+len(nodes)] @ m[0]
        raw = scores.copy()
        doc_scores = m[1+len(nodes):1+len(nodes)+len(docs)] @ m[0]
        hints = json.loads(_text(g, ".projectmap/tasks.json") or "{}")
        words = re.findall(r"[\w$]+", query.lower())
        targets = {key for terms, keys in hints.items() if all(any(w.startswith(t) for w in words)
                                                              for t in terms.lower().split()) for key in keys}
        for i, node in enumerate(nodes):
            if _key(node) in targets:
                scores[i] += .35
            if node["label"].lower() in words or node["label"] == args.get("focus"):
                scores[i] += .75
        for i, node in enumerate(nodes):
            if node["path"] in self.secondary and not alternate:
                scores[i] -= .15
        index = {n["id"]: i for i, n in enumerate(nodes)}
        if views:
            extra = scores.copy()
            for key, sim in zip(views, m[-len(views):] @ m[0]):
                i = index[key]
                extra[i] += sim - m[i+1] @ m[0]
            second = rank(g, nodes, extra)
            # A node without direct evidence cannot be promoted just by propagated scores.
            for key, i in index.items():
                if key not in views:
                    second[i] = -np.inf
        scores = rank(g, nodes, scores)
        best = (merge_views(scores, second) if views else np.argsort(-scores, kind="stable"))[:5]
        def lines(order):
            return [f"{nodes[i]['path']}:{nodes[i]['line']} {nodes[i]['label']}" for i in order]

        def fits(items):
            return all(count("\n".join(items[:k] + ["…"])) <= budget for k in range(1, len(items)+1))

        rows = lines(best)
        mode = args.get("mode", "hybrid")
        if (mode in ("hybrid", "neighbors", "perspectives", "neighbor_control", "fusion", "semantic_leader", "leader", "candidates", "summaries") and len(best) == 5
                and not (targets or args.get("focus"))
                and not any(n["label"].lower() in words for n in nodes) and fits(rows)):
            if self.reranker:
                from projectmap.rerank import promote
                proposed = promote(best, raw, nodes, query, self.reranker)
                if proposed is not best and fits(lines(proposed)):
                    best, rows = proposed, lines(proposed)
            if self.candidates and mode != "leader":
                from projectmap.candidates import expand, representations
                if self._candidate_graph is not g.data:
                    self._candidate_text = representations(g, nodes)
                    self._candidate_graph = g.data
                try:
                    # Independent batch so a failure cannot take down the original retriever.
                    vectors = self.vectors.vectors([query] + self._candidate_text)
                except (OSError, ValueError, KeyError, sqlite3.Error):
                    pass
                else:
                    protected = {i for i in best if views and second[i] > scores[i]}
                    scope = self.secondary if alternate else set(self.paths) - self.secondary
                    similarities = vectors[1:] @ vectors[0]
                    proposed = expand(g, nodes, best, protected, scope, similarities)
                    if fits(lines(proposed)):
                        best, rows = proposed, lines(proposed)
                    if self.summaries and mode != "candidates":
                        evidence = None
                        if mode in ("hybrid", "neighbors", "perspectives", "neighbor_control", "fusion"):
                            merged = np.maximum(scores, second) if views else scores
                            evidence = (*np.split(similarities, 2), merged)
                        try:
                            refined = self.summaries.apply(
                                g, nodes, self.vectors, query, best, protected, scope,
                                scorer=self.reranker if mode != "summaries" else None,
                                evidence=evidence, use_pairs=mode != "fusion",
                                neighbor_mode=mode if mode in ("hybrid","neighbors","neighbor_control") else None,
                                fits=lambda order: fits(lines(order)))
                        except (OSError, ValueError, KeyError, sqlite3.Error):
                            refined = best
                        if refined is not best and fits(lines(refined)):
                            best, rows = refined, lines(refined)
        # Append to the final shortlist using the original symbol similarities.
        # Only the first five produce call hints. No additional embedding request.
        limit = 20 if verification else args.get("limit", 5)
        shortlist = list(best) if verification else None
        if limit > 5 and len(best) == 5:
            eligible = self.secondary if alternate else set(self.paths) - self.secondary
            seen = set(rows)
            for i in np.argsort(-raw, kind="stable"):
                if len(rows) >= min(limit, 20 if verification else 10):
                    break
                if nodes[i]["path"] not in eligible:
                    continue
                row = lines([i])[0]
                if row not in seen:
                    rows.append(row)
                    seen.add(row)
                    if verification:
                        shortlist.append(i)
        if verification:
            return [nodes[i] for i in shortlist]
        if docs:
            j = int(np.argmax(doc_scores))
            rows.append(f"Док. {docs[j][0]} {docs[j][1][:150]}")
        for i in best:
            node = nodes[i]
            for direction, edges, other in [("←", g.inc, "from"), ("→", g.out, "to")]:
                adjacent = [e for e in edges.get(node["id"], []) if e["rel"] in CALLS and e[other] in index]
                if not adjacent:
                    continue
                adjacent.sort(key=lambda e: -scores[index[e[other]]])
                links = []
                for e in adjacent[:3]:
                    peer = g.nodes[e[other]]
                    line = e["line"] if other == "from" else peer["line"]
                    mark = "?" if e.get("how") == "unique" else ""
                    links.append(f"{peer['label']}{mark}@{peer['path']}:{line}")
                extra = f" +{len(adjacent)-3}" if len(adjacent) > 3 else ""
                rows.append(f"{node['label']} {direction} " + ", ".join(links) + extra)
        kept = []
        for row in rows:
            if count("\n".join(kept + [row, "…"])) > budget:
                return "\n".join(kept + ["…"])
            kept.append(row)
        return "\n".join(kept)
