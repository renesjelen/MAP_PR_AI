"""Bounded normalization of caller-supplied LSP observations; never a proof of execution."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from urllib.parse import urlsplit, unquote
from urllib.request import url2pathname

from .python_calls import call_occurrences
from .task_tools import _checked, digest

SCHEMA = "projectmap.lsp-observations.v2"
ENCODINGS = {"utf-8": ("utf8", 1), "utf-16": ("utf-16-le", 2),
             "utf-32": ("utf-32-le", 4)}


class ObservationError(ValueError):
    pass


def need(ok):
    if not ok:
        raise ValueError("Invalid LSP observation envelope")


def sha(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.+ -]{1,100}", value) is not None


def point(text, position, encoding):
    need(isinstance(position, dict) and set(position) == {"line", "character"})
    row, col = position["line"], position["character"]
    need(type(row) is type(col) is int and row >= 0 and col >= 0)
    lines = text.split("\n")
    if row >= len(lines):
        raise ObservationError("DIFFERENT_POSITION")
    line = lines[row]
    codec, width = ENCODINGS[encoding]
    raw = line.encode(codec)
    if col * width > len(raw):
        raise ObservationError("DIFFERENT_POSITION")
    try:
        index = len(raw[:col * width].decode(codec))
    except UnicodeError:
        raise ObservationError("DIFFERENT_POSITION") from None
    return row, index


def span(text, value, encoding):
    need(isinstance(value, dict) and set(value) == {"start", "end"})
    start, end = point(text, value["start"], encoding), point(text, value["end"], encoding)
    if start > end:
        raise ObservationError("DIFFERENT_POSITION")
    return start, end


def uri_path(g, value):
    # No UNC, query, fragment, credentials, double decoding or arbitrary disk read.
    if (not isinstance(value, str) or len(value) > 4096
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ObservationError("OUTSIDE_SCOPE")
    try:
        parts = urlsplit(value)
        if parts.scheme != "file" or parts.netloc or parts.query or parts.fragment:
            raise ValueError
        decoded = unquote(parts.path, errors="strict")
        if any(c in decoded for c in ("\x00", "\r", "\n", "%", "\\")):
            raise ValueError
        # Pyright on Windows returns file:///c%3A/...; decode once before
        # the platform pathname conversion. Percent signs after decoding are
        # already forbidden above, so this cannot enable double decoding.
        path = Path(url2pathname(decoded))
        root = g.root.resolve()
        if not path.is_absolute() or ".." in path.parts or path.anchor != root.anchor:
            raise ValueError
        rel = path.relative_to(root).as_posix()
        if path != root / rel or "file:" + rel not in g.nodes:
            raise ValueError
        # The checked source reader also enforces active authority and release scope.
        return rel
    except (ValueError, UnicodeError, OSError):
        raise ObservationError("OUTSIDE_SCOPE") from None


def definition_span(text, anchor):
    # Exact terminal identifier of the source-derived symbol, including decorated defs.
    name = anchor["symbol_id"].partition("::")[2].rsplit(".", 1)[-1]
    matches = []
    lines = text.split("\n")
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        first = min([node.lineno] + [e.lineno for e in node.decorator_list])
        if node.name != name or [first, node.end_lineno] != anchor["lines"]:
            continue
        row = node.lineno - 1
        match = re.match(r"\s*(?:async\s+def|def|class)\s+([^\s:(\[]+)", lines[row])
        if match and match[1] == name:
            matches.append(((row, match.start(1)), (row, match.end(1))))
    return matches[0] if len(matches) == 1 else None


def compare_lsp(g, report, envelope):
    need(isinstance(envelope, dict) and set(envelope) == {
        "schema", "provider", "graph_revision", "index_digest", "encoding", "documents", "observations"})
    need(envelope["schema"] == SCHEMA and sha(envelope["graph_revision"]) and sha(envelope["index_digest"]))
    provider = envelope["provider"]
    need(isinstance(provider, dict) and set(provider) == {"name", "version"}
         and all(identifier(v) for v in provider.values()))
    encoding = envelope["encoding"]
    need(isinstance(encoding, str) and encoding in ENCODINGS)
    docs = envelope["documents"]
    rows = envelope["observations"]
    need(isinstance(docs, list) and len(docs) <= 128 and isinstance(rows, list) and 1 <= len(rows) <= 64)
    by_uri = {}
    by_path = {}
    for doc in docs:
        need(isinstance(doc, dict) and set(doc) == {"uri", "text_digest", "version", "saved"}
             and isinstance(doc["uri"], str) and len(doc["uri"]) <= 4096 and sha(doc["text_digest"])
             and type(doc["version"]) is int and doc["version"] >= 0 and type(doc["saved"]) is bool)
        need(doc["uri"] not in by_uri)
        by_uri[doc["uri"]] = doc
        try:
            path = uri_path(g, doc["uri"])
        except ObservationError:
            continue  # No use or read of an out-of-scope declaration.
        need(path not in by_path)  # Distinct URI spellings cannot supply rival pins.
        by_path[path] = doc

    def current(uri):
        path = uri_path(g, uri)
        doc = by_path.get(path)
        if doc is None:
            raise ObservationError("NO_DOCUMENT")
        if not doc["saved"]:
            raise ObservationError("UNSAVED_DOCUMENT")
        try:
            text = _checked(g, path)
        except (ValueError, OSError):
            raise ObservationError("STALE_DOCUMENT") from None
        if digest(text) != doc["text_digest"]:
            raise ObservationError("STALE_DOCUMENT")
        return path, text, doc

    def location(value, query=None, origin=None):
        need(isinstance(value, dict))
        if set(value) == {"uri", "range"}:
            uri, rng = value["uri"], value["range"]
        else:
            need(set(value) in ({"targetUri", "targetRange", "targetSelectionRange"},
                                {"targetUri", "targetRange", "targetSelectionRange", "originSelectionRange"}))
            uri, rng = value["targetUri"], value["targetSelectionRange"]
            if "originSelectionRange" in value and origin is not None:
                if span(origin, value["originSelectionRange"], encoding) != query:
                    raise ObservationError("DIFFERENT_POSITION")
        path, text, doc = current(uri)
        selected = span(text, rng, encoding)
        if "targetRange" in value:
            outer = span(text, value["targetRange"], encoding)
            if not outer[0] <= selected[0] <= selected[1] <= outer[1]:
                raise ObservationError("DIFFERENT_POSITION")
        return path, text, doc, selected

    claims = {c["claim_id"]: c for c in report["claims"]}
    seen = set()
    results = []
    for row in rows:
        need(isinstance(row, dict) and set(row) == {
            "claim_id", "input_digest", "uri", "position", "available", "definitions", "references", "diagnostics"})
        identity = row["claim_id"]
        need(isinstance(identity, str) and identity in claims and identity not in seen
             and sha(row["input_digest"]) and type(row["available"]) is bool)
        need(all(isinstance(row[k], list) and len(row[k]) <= 64 for k in ("definitions", "references", "diagnostics")))
        seen.add(identity)
        claim = claims[identity]
        result = {"provider": "lsp", "claim_id": identity, "status": "MATCH",
                  "relation": "definition", "references": [], "diagnostics": []}
        try:
            if not row["available"]:
                raise ObservationError("PROVIDER_UNAVAILABLE")
            if envelope["graph_revision"] != report["graph_revision"] or row["input_digest"] != claim["input_digest"]:
                raise ObservationError("STALE_SNAPSHOT")
            if claim["status"] != "verified":
                raise ObservationError("LOCAL_UNRESOLVED")
            path, text, doc = current(row["uri"])
            selector = claim["selector"]
            if path != selector["path"]:
                raise ObservationError("DIFFERENT_POSITION")
            pos = point(text, row["position"], encoding)
            sites = call_occurrences(text, selector["line"], selector["spelling"])
            if len(sites) != 1:
                raise ObservationError("LOCAL_UNRESOLVED")
            line, start, end = sites[0]["codepoint"]
            query = ((line, start), (line, end))
            if not query[0] <= pos < query[1]:
                raise ObservationError("DIFFERENT_POSITION")
            result["source"] = {"path": path, "text_digest": doc["text_digest"],
                                "document_version": doc["version"], "codepoint_range": query}
            # Separate advisory evidence; no reference is classified as a call.
            for ref in row["references"]:
                p, _, d, r = location(ref)
                result["references"].append({"path": p, "text_digest": d["text_digest"],
                    "document_version": d["version"], "codepoint_range": r, "relation": "reference_advisory"})
            for diag in row["diagnostics"]:
                need(isinstance(diag, dict) and set(diag) <= {"range", "severity", "message", "code", "source", "codeDescription"}
                     and {"range", "message"} <= set(diag))
                # Standard Pyright diagnostic metadata; validate shape without
                # accessing or echoing the external URI.
                if 'codeDescription' in diag:
                    description=diag['codeDescription']
                    need(isinstance(description,dict) and set(description)=={'href'}
                         and isinstance(description['href'],str) and len(description['href'])<=4096)
                severity = diag.get("severity")
                need(severity is None or type(severity) is int and 1 <= severity <= 4)
                result["diagnostics"].append({"codepoint_range": span(text, diag["range"], encoding),
                                                "severity": severity, "relation": "diagnostic_advisory"})
            definitions = row["definitions"]
            if not definitions:
                raise ObservationError("NO_EXTERNAL_TARGET")
            if len(definitions) != 1:
                raise ObservationError("AMBIGUOUS")
            p, target_text, d, r = location(definitions[0], query, text)
            target = claim["transitions"][-1]
            if p != target["path"]:
                raise ObservationError("DIFFERENT_TARGET")
            if d["text_digest"] != target["file_text_digest"]:
                raise ObservationError("STALE_DOCUMENT")
            if r != definition_span(target_text, target):
                raise ObservationError("DIFFERENT_POSITION")
            result["target"] = {"path": p, "symbol_id": target["symbol_id"],
                "text_digest": d["text_digest"], "document_version": d["version"], "codepoint_range": r}
        except ObservationError as exc:
            result["status"] = str(exc)
        results.append(result)
    return {"observations": results, "uncompared": [c for c in claims if c not in seen],
            "trust": "external_declaration_only", "proves_execution": False, "scope": "definition_only",
            "provenance": {"schema": SCHEMA, "provider": provider, "position_encoding": encoding,
                           "graph_revision": envelope["graph_revision"], "index_digest": envelope["index_digest"],
                           "provider_authentication": "caller_supplied_unverified"}}
