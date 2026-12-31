"""Deterministic, read-only static Python call claims. No model or project execution.

Protocol v1 deliberately refuses unsupported/dynamic routes. A graph is an index,
not an authority: independently replay the explicit resolver on pinned source.
"""
from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Mapping

from . import __version__
from .explore import graph_revision
from .graphbuf import file_id, symbol_id
from .lang_python import extract_python
from .python_calls import Collector, Link, dotted, follow
from .task_tools import _checked, digest
from .structured_alternatives import normalize, possibilities, spelling as callable_spelling

SCHEMA = "projectmap.structured-call-claim.v1"
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf8")).hexdigest()


def _snapshot(g):
    revision = graph_revision(g, check_disk=True)
    inputs = sorted((n["path"], n["content_sha256"], n.get("text_sha256"))
                    for n in g.nodes.values() if n["kind"] == "file")
    return revision, _hash(inputs)


class _Sources(Mapping):
    """Lazy source replay. Membership uses the visible graph; reads use its guard."""
    def __init__(self, g):
        self.g = g
        self.paths = {n["path"] for n in g.nodes.values()
                      if n["kind"] == "file" and n["path"].endswith(".py")}
        self.texts, self.trees, self.facts = {}, {}, {}

    def __iter__(self):
        return iter(self.paths)

    def __len__(self):
        return len(self.paths)

    def __contains__(self, path):
        return path in self.paths

    def text(self, path):
        if path not in self.paths:
            raise ValueError("source outside Python snapshot")
        if path not in self.texts:
            self.texts[path] = _checked(self.g, path)
        return self.texts[path]

    def tree(self, path):
        if path not in self.trees:
            self.trees[path] = ast.parse(self.text(path))
        return self.trees[path]

    def __getitem__(self, path):
        if path not in self.paths:
            raise KeyError(path)
        if path not in self.facts:
            facts = extract_python(path, self.text(path))
            if facts.error or facts.bindings is None:
                raise ValueError("unavailable source bindings")
            self.facts[path] = facts
        return self.facts[path]

    def symbol(self, key):
        path, qualname = key
        hits = [s for s in self[path].symbols if s.kind != "module" and s.qualname == qualname]
        return hits[0] if len(hits) == 1 else None

    def proof(self, path, start, end):
        text = self.text(path)
        lines = text.split("\n")
        if not (type(start) is type(end) is int and 1 <= start <= end <= len(lines)):
            raise ValueError("source range outside file")
        fragment = "\n".join(lines[start-1:end])
        node = self.g.nodes[file_id(path)]
        return {"path": path, "lines": [start, end], "text": fragment,
                "text_digest": digest(fragment), "file_text_digest": digest(text),
                "file_input_digest": node["content_sha256"]}


class _Symbols:
    def __init__(self, sources):
        self.sources = sources

    def get(self, key):
        return self.sources.symbol(key)


def _source_owner(tree, line, spelling, path):
    """Reject same-line multiple occurrences, unindexed lexical owners and decorators."""
    matches = []

    def walk(node, names=(), location="body"):
        if isinstance(node, ast.Call) and node.lineno == line and callable_spelling(node.func) == spelling:
            matches.append((node, names, location))
        if isinstance(node, DEFS):
            for field, value in ast.iter_fields(node):
                for child in value if isinstance(value, list) else [value]:
                    if isinstance(child, ast.AST):
                        walk(child, names + ((node.name, type(node)),) if field == "body" else names,
                             location if field == "body" else "header")
        else:
            for child in ast.iter_child_nodes(node):
                walk(child, names, location)

    walk(tree)
    if len(matches) != 1:
        return None, None
    call, names, location = matches[0]
    if location != "body" or any(kind is not ast.ClassDef for _, kind in names[:-1]):
        return None, None
    if not names or names[-1][1] is ast.ClassDef:
        return call, file_id(path)
    return call, symbol_id(path, ".".join(name for name, _ in names))


def _guards(paths, sources):
    guards = set()
    for path in paths:
        parts = path.split("/")
        for i in range(1, len(parts)):
            init = "/".join(parts[:i] + ["__init__.py"])
            if init in sources:
                guards.add(init)
    return sorted(guards.difference(paths))


def _graph_candidates(g, owner, line, spelling):
    exact, fallback = [], []
    for edge in g.out.get(owner, ()):
        if edge["from"] != owner or edge["rel"] not in ("calls", "covers"):
            continue
        if edge["to"] not in g.nodes or g.nodes[edge["to"]]["kind"] != "symbol":
            continue
        for site in edge.get("sites", ()):
            if len(site) != 4:
                raise ValueError("invalid graph call site")
            number, name, via, guards = site
            if number == line and name == spelling:
                exact.append((edge["to"], via, guards))
        if not edge.get("sites") and edge.get("line") == line:
            fallback.append((edge["to"], [], []))
    # A fallback is not an authoritative site. But if it names a competing target
    # at this line, refuse rather than silently choose the explicit candidate.
    return exact, fallback


def _seal(record):
    # ID denotes selector + source input, separately from complete evidence digest.
    record["claim_id"] = _hash([SCHEMA, record["selector"], record["input_digest"],
                                 record["graph_revision"]])
    record["evidence_id"] = _hash(record)
    return record


def build_claim(g, path, line, spelling):
    """Return canonical claim or explicit uncertainty; errors fail closed."""
    if (not isinstance(path, str) or type(line) is not int or line < 1
            or not isinstance(spelling, str)):
        raise ValueError("expected visible Python path, positive line and callable spelling")
    spelling = normalize(spelling)
    revision, input_digest = _snapshot(g)
    sources = _Sources(g)
    tree = sources.tree(path)
    call, owner = _source_owner(tree, line, spelling, path)
    origin = sources.proof(path, line, call.end_lineno if call else line)
    selector = {"path": path, "line": line, "spelling": spelling}
    result = {"schema": SCHEMA, "producer_version": __version__, "selector": selector,
              "kind": "python_static_call", "from": {"symbol_id": owner, **origin},
              "via": [], "to": None, "path": path, "lines": origin["lines"],
              "input_digest": input_digest, "graph_revision": revision,
              "confidence": "unresolved", "status": "uncertain", "candidates": [], "guards": []}

    def finish(reason):
        if result["status"] == "uncertain":
            alternatives, unknown = [], "call_site_or_route_not_proven"
            if reason in ("binding_not_statically_unique", "multiple_graph_targets",
                          "explicit_binding_unresolved", "local_definition_unresolved"):
                alternatives, unknown = possibilities(g, sources, path, call, _Symbols(sources), _guards)
            for alternative in alternatives:
                alternative["alternative_id"] = _hash(alternative)
            by_id = {a["alternative_id"]: a for a in alternatives}
            alternatives = [by_id[key] for key in sorted(by_id)]
            result["alternatives"] = alternatives
            result["unknown_reason"] = unknown
            result["candidates"] = sorted({a["to"]["symbol_id"] for a in alternatives})
            if len(result["candidates"]) > 1:
                reason = "multiple_source_bound_possibilities"
            elif result["candidates"]:
                reason = "untrusted_single_source_possibility"
        result["reason"] = reason
        if _snapshot(g) != (revision, input_digest):
            raise ValueError("source snapshot changed during verification")
        return _seal(result)

    if not owner or owner not in g.nodes:
        return finish("call_site_or_owner_ambiguous")
    owner_node = g.nodes[owner]
    if owner_node["path"] != path or (owner_node["kind"] == "symbol" and
            not owner_node["line"] <= line <= call.end_lineno <= owner_node["end_line"]):
        return finish("owner_range_conflict")
    if owner_node["kind"] == "symbol":
        own = sources.symbol((path, owner.partition("::")[2]))
        if own is None or (own.line, own.end_line) != (owner_node["line"], owner_node["end_line"]):
            return finish("owner_definition_conflict")

    exact, fallback = _graph_candidates(g, owner, line, spelling)
    result["candidates"] = sorted({row[0] for row in exact + fallback})
    if len(result["candidates"]) > 1:
        return finish("multiple_graph_targets")

    bindings = sources[path].bindings
    key = (line, spelling)
    explicit = bindings.sites.get(key)
    if isinstance(explicit, Link):
        target, via = follow(path, explicit, spelling.partition(".")[2], sources, _Symbols(sources))
        if target is None:
            return finish("explicit_binding_unresolved")
        coordinates = [[p, n] for p, n in via]
        guard_paths = _guards([p for p, _ in via] + [target.path], sources)
        expected = (symbol_id(target.path, target.qualname), coordinates, guard_paths)
        observed = {(to, tuple(tuple(step) for step in steps), tuple(guards))
                    for to, steps, guards in exact}
        if observed != {(expected[0], tuple(tuple(step) for step in coordinates), tuple(guard_paths))}:
            return finish("graph_source_route_conflict")
    else:
        # A local unqualified call must be a lexical module definition, not an
        # inferred unique-name match or a receiver with dynamic dispatch.
        collector = Collector()
        collector.body(tree.body)
        local = [scope.lookup(spelling, line) for number, name, scope in collector.pending
                 if number == line and name == spelling]
        if "." in spelling or local != ["local"] or key in bindings.sites:
            return finish("binding_not_statically_unique")
        target = sources.symbol((path, spelling))
        if target is None or bindings.exports.get(spelling) not in ("function", "class"):
            return finish("local_definition_unresolved")
        if exact or {x[0] for x in fallback} != {symbol_id(target.path, target.qualname)}:
            return finish("graph_source_target_conflict")
        via, guard_paths = (), []

    terminal_id = symbol_id(target.path, target.qualname)
    node = g.nodes.get(terminal_id)
    if node is None or node["path"] != target.path or (node.get("line"), node.get("end_line")) != (target.line, target.end_line):
        return finish("terminal_definition_conflict")

    proofs = []
    for hop_path, hop_line in via:
        imports = [n for n in ast.walk(sources.tree(hop_path))
                   if isinstance(n, (ast.Import, ast.ImportFrom)) and n.lineno == hop_line]
        if len(imports) != 1:
            return finish("ambiguous_import_range")
        proofs.append({"kind": "explicit_import", **sources.proof(hop_path, hop_line, imports[0].end_lineno)})
    guards = [{"path": p, "file_text_digest": digest(sources.text(p)),
               "file_input_digest": g.nodes[file_id(p)]["content_sha256"]} for p in guard_paths]
    terminal = {"symbol_id": terminal_id, **sources.proof(target.path, target.line, target.end_line)}
    result.update(via=proofs, guards=guards, to=terminal, status="verified",
                  confidence="static_unique", candidates=[terminal_id])
    return finish("static_binding_and_source_route")


def verify_claim(g, claim):
    """Do not trust caller-provided endpoints, ordering, digests or evidence ID."""
    if not isinstance(claim, dict) or claim.get("schema") != SCHEMA:
        raise ValueError("unsupported structured claim schema")
    selector = claim.get("selector")
    if not isinstance(selector, dict) or set(selector) != {"path", "line", "spelling"}:
        raise ValueError("invalid claim selector")
    rebuilt = build_claim(g, selector["path"], selector["line"], selector["spelling"])
    if rebuilt["status"] != "verified" or _hash(claim) != _hash(rebuilt):
        raise ValueError("claim is not supported by current source and graph")
    return rebuilt



def verify_uncertain_claim(g, claim):
    """Rebuild possible-only evidence; never promote an uncertain route to verified."""
    if not isinstance(claim, dict) or claim.get("schema") != SCHEMA or claim.get("status") != "uncertain":
        raise ValueError("unsupported uncertainty record")
    selector = claim.get("selector")
    if not isinstance(selector, dict) or set(selector) != {"path", "line", "spelling"}:
        raise ValueError("invalid uncertainty selector")
    rebuilt = build_claim(g, selector["path"], selector["line"], selector["spelling"])
    if rebuilt["status"] != "uncertain" or _hash(claim) != _hash(rebuilt):
        raise ValueError("uncertainty evidence is not supported by current source and graph")
    return rebuilt
