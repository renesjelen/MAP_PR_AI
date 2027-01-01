"""Generate function summaries offline at index time, never from search queries."""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import build_opener, ProxyHandler, Request

from projectmap.task_tools import _checked, digest, CALLS
from projectmap.hybrid import LocalOnly

SYSTEM = "В одной короткой фразе по-русски опиши, что делает функция. Начни с глагола. Без имени функции и пояснений."
OPTIONS = {"temperature": 0, "max_tokens": 96, "format": "chatml-no-thinking-v1"}


def complete(model, prompt, system=SYSTEM, limit=OPTIONS['max_tokens']):
    wire = ("<|im_start|>system\n" + system + "<|im_end|>\n<|im_start|>user\n" +
            prompt.replace("<|", "< |") + "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")
    data = dict(model=model, prompt=wire, temperature=OPTIONS["temperature"], max_tokens=limit,
                stop=["<|im_end|>", "\n"], stream=False)
    result = local("v1/completions", data)["choices"][0]
    return result["text"].strip() if result["finish_reason"] != "length" else ""


def local(route, data=None):
    if os.getenv("PROJECTMAP_NO_MODELS")=="1":
        raise OSError("Local model requests disabled for this process")
    req = Request("http://127.0.0.1:1234/" + route, json.dumps(data).encode() if data else None,
                  {"Content-Type":"application/json"})
    with build_opener(ProxyHandler({}), LocalOnly()).open(req, timeout=120 if data else 5) as response:
        return json.load(response)


def cache_path(root, filename="descriptions.json"):
    path = root / ".projectmap/out" / filename
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Недопустимый путь кеша описаний")
    return path


def read_cache(root, filename="descriptions.json"):
    try:
        data = json.loads(cache_path(root, filename).read_text(encoding="utf8"))
        if isinstance(data, dict) and isinstance(data.get("items"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"items": {}}


def inputs(g, nodes):
    sources = {}
    for n in nodes:
        path = n["path"]
        if path not in sources:
            sources[path] = _checked(g, path).encode("utf8")
        a, b = n["span"]
        code = sources[path][a:b].decode("utf8")
        def peers(edges, side):
            return sorted({g.nodes[e[side]]["label"] for e in edges.get(n["id"], ())
                           if e["rel"] in CALLS})[:12]
        body = code if len(code) <= 3600 else code[:2700] + "\n…\n" + code[-900:]
        value = dict(file=path, function=n["label"], callers=peers(g.inc,"from"),
                     calls=peers(g.out,"to"), code=body)
        prompt = json.dumps(value, ensure_ascii=False)
        yield n["id"], digest(json.dumps([SYSTEM, OPTIONS, prompt, digest(code)], ensure_ascii=False)), prompt


def save(path, data):
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf8", delete=False) as f:
            temporary = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def generate(g, model, paths, request=local, infer=complete, *, filename="descriptions.json",
             entries=inputs, validator=None, retry="Опиши только основной результат функции.", guard=None, progress=None, preserve_revision=False, max_items=None, priority=None):
    validator = validator or valid
    if guard:
        guard()
    meta = next((m for m in request("api/v1/models")["models"] if any(x["id"] == model for x in m["loaded_instances"])), None)
    if not meta:
        raise ValueError("Модель описаний не загружена в LM Studio")
    revision = digest(json.dumps([model, meta["size_bytes"], meta.get("quantization")], sort_keys=True))
    path = cache_path(g.root, filename)
    if preserve_revision and path.is_file():
        try:
            old = json.loads(path.read_text(encoding="utf8"))
            if (not isinstance(old, dict) or not isinstance(old.get("items"), dict)
                    or not isinstance(old.get("revision"), str) or not isinstance(old.get("model"), str)):
                raise ValueError("Invalid cache schema")
        except (OSError,ValueError,TypeError):
            raise ValueError("Existing cache is unreadable; preserve it and repair explicitly") from None
    else:
        old = read_cache(g.root, filename)
    if old.get("revision") != revision or old.get("model") != model:
        if preserve_revision and old["items"]:
            raise ValueError("Existing cache uses another model revision; explicit regeneration required")
        old = {"items": {}}
    selected = set(paths)
    nodes = [n for n in g.nodes.values() if n["kind"] == "symbol" and n["path"] in selected and n.get("span")]
    data = {"model": model, "revision": revision, "items": {}}
    pending = []
    eligible = 0
    for key, fingerprint, prompt in entries(g, nodes):
        eligible += 1
        item = old["items"].get(key)
        if isinstance(item, dict) and item.get("hash") == fingerprint and validator(item.get("text")):
            data["items"][key] = item
        else:
            pending.append((key, fingerprint, prompt))

    if priority is not None:
        pending.sort(key=lambda item: priority(g.nodes[item[0]]))
    missing = len(pending)
    if max_items is not None:
        if type(max_items) is not int or max_items < 0:
            raise ValueError("Invalid enrichment budget")
        pending = pending[:max_items]

    def describe(item):
        key, fingerprint, prompt = item
        text = " ".join(infer(model, prompt).split())
        if not validator(text):
            text = " ".join(infer(model, retry + "\n" + prompt).split())
        return key, fingerprint, text

    def checkpoint():
        if guard:
            guard()
        save(path, data)

    if progress:
        progress(filename, len(data["items"]), eligible, 0, len(pending))
    with ThreadPoolExecutor(max_workers=4) as pool:
        for start in range(0, len(pending), 8):
            if guard:
                guard()
            prior = len(data["items"])
            failure = None
            try:
                # Submitted together, collected in deterministic order.
                # A single failed request does not discard other completed
                # responses in this bounded batch.
                futures = [pool.submit(describe, item) for item in pending[start:start+8]]
                for future in futures:
                    try:
                        key, fingerprint, text = future.result()
                    except Exception as exc:
                        if failure is None:
                            failure = exc
                        continue
                    if validator(text):
                        data["items"][key] = {"hash": fingerprint, "text": text}
            except BaseException:
                if len(data["items"]) > prior:
                    checkpoint()
                raise
            if failure is not None:
                if len(data["items"]) > prior:
                    checkpoint()
                raise failure
            checkpoint()
            if progress:
                progress(filename, len(data["items"]), eligible, min(start+8,len(pending)), len(pending))
    if not missing and (data != old or not path.exists()):
        checkpoint()
    return len(data["items"]), eligible, len(pending)


def valid(text):
    return (isinstance(text, str) and 10 <= len(text) <= 400 and "<|" not in text
            and "<think>" not in text and bool(re.search("[а-яА-ЯёЁ]{3}", text)))


def refresh(g, config):
    """Logging must stay off stdout, which may be an MCP transport."""
    import sys
    from http.client import HTTPException
    try:
        count, total, requests = generate(g, config.description_model, config.description_paths)
        print(f"Описания функций: {count}/{total}, функций на генерацию: {requests}", file=sys.stderr)
        if config.description_perspectives:
            from projectmap.perspectives import build
            count, total, requests = build(g, config.description_model, config.description_paths)
            print(f"Пары описаний: {count}/{total}, функций на генерацию: {requests}", file=sys.stderr)
        if config.description_neighbors:
            from projectmap.neighbors import build as build_neighbors
            count, total, requests = build_neighbors(g, config.description_model, config.description_paths)
            print(f"Описания с соседями: {count}/{total}, функций на генерацию: {requests}", file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, IndexError, HTTPException) as exc:
        print(f"Описания не обновлены ({type(exc).__name__}). Сохранён прежний кеш.", file=sys.stderr)


def fresh(g, nodes, model, *, filename="descriptions.json", entries=inputs, validator=valid):
    """Only serve entries whose source, call context and generator settings still match."""
    data = read_cache(g.root, filename)
    if data.get("model") != model:
        return {}
    result = {}
    for key, fingerprint, _ in entries(g, [n for n in nodes if n.get("span")]):
        item = data["items"].get(key)
        if isinstance(item, dict) and item.get("hash") == fingerprint and validator(item.get("text")):
            result[key] = item["text"]
    return result

def refine(best, protected, plain, named):
    """Use at most one corroborated result, leaving the leading three untouched."""
    import numpy as np
    if len(best) != 5 or len(plain) < 5 or len(named) != len(plain):
        return best
    plain, named = np.asarray(plain), np.asarray(named)
    order = np.argsort(-plain, kind="stable")
    candidate = order[0]
    corroboration = np.argsort(-named, kind="stable")[:3]
    if candidate in best or candidate not in corroboration:
        return best
    if candidate != corroboration[0] and plain[candidate] - plain[order[1]] < .02:
        return best
    weakest = min((4, 3), key=lambda slot: plain[best[slot]] + named[best[slot]])
    if best[weakest] in protected:
        return best
    result = list(best)
    result[weakest] = candidate
    return result


def semantic_leader(best, plain, named, query, labels, scorer):
    """Promote within the final five only on confident cross-model agreement."""
    import math
    if len(best) != 5 or not scorer:
        return best
    def winner(scores, margin):
        if len(scores) != 5 or not all(map(math.isfinite, scores)):
            return None
        first, second = sorted(range(5), key=scores.__getitem__, reverse=True)[:2]
        return first if scores[first] - scores[second] >= margin else None

    first = winner([plain[i] for i in best], .05)
    if not first or first != winner([named[i] for i in best], .05):
        return best
    try:
        values = list(map(float, scorer(query, [labels[i] for i in best])))
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        return best
    if first != winner(values, 3.0):
        return best
    return [best[first], *(i for j, i in enumerate(best) if j != first)]


class SummarySearch:
    def __init__(self, model, perspectives=None, neighbors=None):
        self.neighbors = neighbors
        self.perspectives = perspectives
        self.model = model
        self.graph = None
        self.stamp = None

    def apply(self, g, nodes, vectors, query, best, protected, scope, *, scorer=None, fits=None, evidence=None, use_pairs=True, neighbor_mode=None):
        import numpy as np
        from projectmap.intent import words
        stamp = cache_path(g.root).stat().st_mtime_ns
        if self.graph is not g.data or self.stamp != stamp:
            self.data = fresh(g, nodes, self.model)
            self.graph, self.stamp = g.data, stamp
        indexes = [i for i,n in enumerate(nodes) if n["path"] in scope]
        if (len(indexes) < 5 or any(i not in indexes for i in best)
                or any(nodes[i]["id"] not in self.data for i in indexes)):
            return best
        texts = [self.data[nodes[i]["id"]] for i in indexes]
        named = [words(nodes[i]["label"]) + " " + text for i,text in zip(indexes,texts)]
        matrix = vectors.vectors([query] + texts + named)
        scores = np.full((2, len(nodes)), -np.inf)
        scores[:, indexes] = (matrix[1:] @ matrix[0]).reshape(2, -1)
        refined = refine(best, protected, *scores)
        if fits and not fits(refined):
            return best
        order = semantic_leader(refined, *scores, query, dict(zip(indexes, named)), scorer)
        if fits and order is not refined and not fits(order):
            order = refined
        if self.perspectives and evidence is not None:
            proposed = self.perspectives.apply(
                g, nodes, vectors, query, order, indexes, (*evidence, scores[0]), use_pairs)
            if not fits or fits(proposed):
                order = proposed
            if self.neighbors and neighbor_mode:
                def rerank(group, contextual, neighbors):
                    from projectmap.consensus import promote
                    if fits and not fits(group):
                        return group
                    promoted = promote(group, scores, contextual, query, nodes, self.data, neighbors,
                                       getattr(self.perspectives, "pairs", {}), scorer)
                    return group if fits and not fits(promoted) else promoted

                candidate = self.neighbors.apply(g, nodes, vectors, query, order, indexes, scores,
                                                 control=neighbor_mode == "neighbor_control",
                                                 rerank=rerank if neighbor_mode == "hybrid" else None)
                if not fits or fits(candidate):
                    return candidate
        return order
