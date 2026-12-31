"""Stateless symbol excerpts. Offsets index a stable, prioritized list of line numbers."""
from __future__ import annotations

import re

from .brief import stamp, wire
from .budget import counter
from .release import require

OPTIONS = {
    "with_revision": {"type": "boolean"},
    "max_tokens": {"type": "integer", "minimum": 384, "maximum": 8192},
    "focus": {"type": "string", "minLength": 1, "maxLength": 160},
    "radius": {"type": "integer", "minimum": 0, "maximum": 6},
    "offset": {"type": "integer", "minimum": 0},
    "session": {"type": "string", "minLength": 1, "maxLength": 96},
    "since": {"type": "string", "minLength": 1, "maxLength": 600},
}
_EDGES = re.compile(r"^(?:except\b|catch\b|finally\b|rescue\b|case\b|default:|elif\b|else\b\b)")
_EXIT = re.compile(r"^(?:return\b|throw\b|raise\b|yield\b)")
_MAX_RANGES = 16


def _order(lines, focus, radius):
    size = len(lines)
    if focus is not None:
        hits = [i for i, line in enumerate(lines) if focus in line]
        # All direct matches precede context. Never evaluate user text as a pattern.
        nearby = (j for dist in range(radius + 1) for i in hits
                  for j in (i - dist, i + dist) if 0 <= j < size)
        return list(dict.fromkeys(nearby)), len(hits)
    # This is a reading order, not a claim about reachability or exception handling.
    priority = [0, 1, size-1, size-2, size-3]
    exits = []
    for i, line in enumerate(lines):
        s = line.lstrip().lstrip("}").lstrip()
        if _EDGES.match(s):
            priority.extend((i, i-1, i+1))
        elif _EXIT.match(s):
            exits.append(i)
    priority.extend(exits)
    front = dict.fromkeys(i for i in priority if 0 <= i < size)
    return list(front) + [i for i in range(size) if i not in front], None


def _ranges(numbers):
    spans = []
    for n in sorted(numbers):
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return spans


def _receipt(scope, spans):
    # A cache hint, never permission to read. Discard excess ranges, never fill gaps.
    data = ",".join(f"{a}-{b}" for a, b in spans[:_MAX_RANGES])
    return "s1." + data + "." + stamp([scope, data])


def _seen(scope, token, size):
    if not token:
        return set(), False
    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "s1" or parts[2] != stamp([scope, parts[1]]):
        return set(), True
    pairs = parts[1].split(",")
    if len(pairs) > _MAX_RANGES:
        return set(), True
    seen = set()
    last = -1
    for pair in pairs:
        if not re.fullmatch(r"[0-9]{1,9}-[0-9]{1,9}", pair):
            return set(), True
        a, b = map(int, pair.split("-"))
        if not last < a <= b < size:
            return set(), True
        seen.update(range(a, b + 1))
        last = b
    return seen, False


def excerpt(g, node, args, body, first, *, document=None, via=None, scip=None, observed=None, call_site=None):
    for key, spec in OPTIONS.items():
        if key not in args:
            continue
        v = args[key]
        if spec["type"] == "boolean":
            require(type(v) is bool, "Проверьте " + key)
        elif spec["type"] == "integer":
            require(type(v) is int and spec["minimum"] <= v <= spec.get("maximum", v), "Проверьте " + key)
        else:
            require(isinstance(v, str) and v.strip() and len(v) <= spec["maxLength"], "Проверьте " + key)
    require("radius" not in args or "focus" in args, "radius требует focus")
    require("since" not in args or "session" in args, "Для since укажите session")
    focus = args.get("focus")
    require(focus is None or ("\n" not in focus and "\r" not in focus), "focus ищет текст в одной строке")
    limit = args.get("max_tokens", 768)
    count = counter(g.root)
    lines = body.split("\n")
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()
    require(first > 0 and bool(body), "Ошибка диапазона")
    order, hits = _order(lines, focus, args.get("radius", 2))
    start = args.get("offset", 0)
    require(start <= len(order), "offset вне выборки")
    path = node["path"]
    scope = stamp([str(g.root.resolve()), args.get("profile"), args.get("session"),
                   node["id"], path, first, node.get("span"), len(lines),
                   g.nodes["file:" + path]["text_sha256"]])
    if observed:
        scope = stamp([scope, args["at"], args["query"], observed])
    if scip:
        scope = stamp([scope, args.get("at"), args["query"], scip])
    if call_site:
        scope = stamp([scope, call_site])
    seen, reset = _seen(scope, args.get("since"), len(lines))
    active = [(i, n) for i, n in enumerate(order) if i >= start and n not in seen]
    reused = len(order) - start - len(active)
    base = dict(path=path, span=[first, first + len(lines)-1], reused=reused,
                unit="bytes" if count("abc") == 3 else "o200k_base")
    if via is not None:
        base.update(at=args["at"], via=via)
    if observed:
        base["observed"] = observed
    if scip:
        base["scip"] = scip
    if call_site:
        base["call_site"] = call_site
    if args.get("with_revision"):
        require("since" not in args and "session" not in args,
                "with_revision требует выдачи без серверной истории")
        require(document is not None, "Требуется проверенный текст")
        # A span may start or end inside a line, even twice on the same line.
        # Such fragments never prove delivery of a complete editor row.
        full = document.split("\n")
        base["file_sha256"] = g.nodes["file:" + path]["text_sha256"]
        base["fragments"] = [i for i in sorted({first, first+len(lines)-1})
                             if i > len(full) or full[i-1] != lines[i-first]]
    if reset:
        base["reset"] = True
    if hits is not None:
        base["matches"] = hits
    if len(path) > limit * 4:
        return wire(dict(view="details_required", partial=True, reason="path"))

    def render(k, blocked=False):
        selected = sorted(n for _, n in active[:k])
        status = "source" if k else ("not_found" if hits == 0 else
                                     "unchanged" if reused else "end")
        row = dict(base, view=status, partial=k < len(lines),
                   remaining=len(active)-k,
                   next_offset=active[k][0] if k < len(active) else None,
                   lines=[[first+n, lines[n]] for n in selected])
        if blocked:
            row.update(view="line_too_long", blocked_line=first + active[0][1])
        if "session" in args and (selected or seen):
            spans = _ranges(seen.union(selected))
            if len(spans) > _MAX_RANGES:
                row["receipt_partial"] = True
            row["receipt"] = _receipt(scope, spans)
        return wire(row)

    # Limit work before tokenization, including for minified single-line sources.
    # An estimate only chooses a window. The final serialized response is always counted.
    k = total = 0
    for _, n in active[:512]:
        line = lines[n]
        if len(line) > limit * 8:
            break
        total += count(wire([first+n, line])) + 1
        if total > limit + 32:
            break
        k += 1
    if active and not k and len(lines[active[0][1]]) <= limit * 8:
        k = 1
    while k:
        text = render(k)
        size = count(text)
        if size <= limit:
            return text
        k = max(0, k - max(1, (size-limit)*k // size))
    text = render(0, blocked=bool(active))
    local_definition = bool(call_site and call_site.get("binding_status") == "native_local_definition")
    if count(text) > limit or (active and call_site and (via or observed or local_definition) and not args.get("expected_proof")):
        # Discovery can prove a route even when a complete source receipt does
        # not fit. Do not call it a delivered source excerpt. The continuation
        # uses the original selector and proof binding on a larger explicit budget.
        if call_site and (via or observed or local_definition) and not args.get("expected_proof"):
            from .explore import graph_revision, proof_digest
            full = dict(base, file_sha256=g.nodes["file:" + path]["text_sha256"])
            route = dict(view="route", status="source_pending", reason="source_budget",
                         route_basis="observed_dispatch" if observed else ("native_local_definition" if local_definition else "verified_import"),
                         path=path, span=base["span"], call_utf16=call_site["utf16"],
                         partial=True, expected_revision=graph_revision(g,check_disk=True,observed=bool(observed)),
                         expected_proof=proof_digest(full), file_sha256=full["file_sha256"])
            if count(wire(route)) <= limit:
                return wire(route)
        if count(text) > limit:
            return wire(dict(view="details_required", partial=True, reason="budget"))
    return text
