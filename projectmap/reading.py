"""Synchronous client for verified MCP excerpts and already authorized editor buffers.

Use one instance per project, profile, connection and retained conversation.
An explicit acknowledgement concerns delivery, never test execution or access.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import re
import secrets


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Delivery:
    text: str
    path: str
    lines: tuple[int, ...]
    reused: int
    view: str
    next_offset: int | None
    ticket: str | None
    invalidated: tuple[int, ...] = ()


class ReadingClient:
    """rpc(name, **args) returns (text, is_error). No disk access or saved history.

    Every new request supersedes any unconfirmed delivery. Recreate this object
    on transport or profile changes. Leave history=None unless the caller knows
    and tracks the exact lifetime of model-visible history.
    """
    def __init__(self, rpc, *, profile=None, history=None, capacity=4096):
        if not callable(rpc) or type(capacity) is not int or not 1 <= capacity <= 65536:
            raise ValueError("Check rpc and capacity")
        if profile is not None and (not isinstance(profile, str) or not profile.strip()):
            raise ValueError("Invalid profile")
        self._rpc = rpc
        self._profile = profile
        self._capacity = capacity
        self._seen = OrderedDict()
        self.requests = self.transport_bytes = 0
        self.reset(history)

    def reset(self, history=None):
        """Forget all acknowledgements, including delayed ones. Default to no reuse."""
        self._seen.clear()
        self._pending = None
        self._enabled = False
        if history is not None:
            if not isinstance(history, str) or not history.strip():
                raise ValueError("History must be an explicit, nonempty identifier")
            self._enabled = True

    def acknowledge(self, delivery, received):
        """Call only for the complete, retained message. Never acknowledge a local probe."""
        pending = self._pending
        if not pending or pending[0] != delivery.ticket:
            return False
        self._pending = None
        if not isinstance(received, str) or _digest(received) != pending[1]:
            return False
        for key in pending[3]:
            self._seen.pop(key, None)
        for key in pending[2]:
            self._seen[key] = None
            self._seen.move_to_end(key)
            if len(self._seen) > self._capacity:
                self._seen.popitem(last=False)
        return True

    def _render(self, path, revision, rows, fragments, label, partial, remaining=0,
                next_offset=None, force=False):
        if not isinstance(path, str) or not path or '\n' in path or '\r' in path:
            raise ValueError("Invalid source path")
        if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{64}", revision):
            raise ValueError("Missing or invalid file revision")
        path_key = _digest(path)
        retired = tuple(k for k in self._seen if k[0]==path_key and k[1]!=revision) if self._enabled else ()
        invalidated = tuple(sorted({k[2] for k in retired}))
        keys, visible, numbers = [], [], []
        reused = last = 0
        for n, line in rows:
            if type(n) is not int or n <= last or not isinstance(line, str) or '\n' in line:
                raise ValueError("Invalid source row")
            last = n
            key = (path_key, revision, n, _digest(line))
            if self._enabled and n not in fragments:
                if not force and key in self._seen:
                    reused += 1
                    continue
                keys.append(key)
            visible.append(f"{n} {line}")
            numbers.append(n)
        if partial or reused:
            label += " partial"
        if reused:
            label += f" reused={reused}"
        if remaining:
            label += f" remaining={remaining} next_offset={next_offset}"
        if fragments:
            label += " fragments=" + ",".join(str(i) for i in sorted(fragments) if i in numbers)
        if invalidated:
            # Old acknowledged coordinates are no longer current evidence;
            # this is not a claim that the physical source lines were deleted.
            label += " invalidated_prior_rows=" + ",".join(map(str, invalidated[:16]))
            if len(invalidated)>16:label += f" (+{len(invalidated)-16}; full list in Delivery.invalidated)"
        text = "\n".join([label, *visible])
        ticket = None
        if keys or retired:
            ticket = secrets.token_hex(16)
            self._pending = (ticket, _digest(text), tuple(keys[-self._capacity:]), retired)
        return Delivery(text, path, tuple(numbers), reused,
                        "source" if visible else "unchanged", next_offset, ticket, invalidated)

    def source(self, query, *, at=None, at_utf16=None, receiver=None, focus=None, radius=2, offset=0, max_tokens=768, force=False):
        """One checked get_symbol_source per request, including repeated reads."""
        self._pending = None
        args = dict(query=query, with_revision=True, max_tokens=max_tokens, offset=offset)
        if at is not None:
            args["at"] = at
        if at_utf16 is not None:
            if at is None:
                raise ValueError("at_utf16 requires at")
            args["at_utf16"] = at_utf16
        if receiver is not None:
            if not at or not isinstance(receiver, str) or not all(p.isidentifier() for p in receiver.split(".")):
                raise ValueError("Expected a call site and receiver")
            args["receiver"] = receiver
        if focus is not None:
            args.update(focus=focus, radius=radius)
        if self._profile is not None:
            args["profile"] = self._profile
        self.requests += 1
        try:
            raw, error = self._rpc("get_symbol_source", **args)
            self.transport_bytes += len(raw.encode("utf-8"))
            if error:
                return Delivery(raw, "", (), 0, "error", None, None)
            data = json.loads(raw)
            if data["view"] in ("advisory", "route"):
                # No source delivery / no cache acknowledgement. The caller
                # may explicitly inspect a declaration or retry the route.
                return Delivery(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                                "", (), 0, data["view"], None, None)
            if data["view"] in ("details_required", "not_found", "line_too_long", "end"):
                # Keep the actual blocker and cursor. Do not treat it as a cache hit.
                data.pop("file_sha256", None)
                return Delivery(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                                data.get("path", ""), (), 0, data["view"], data.get("next_offset"), None)
            if data["view"] != "source" or data.get("reused") != 0 or not data["lines"]:
                raise ValueError("Expected a fresh MAP_PR_AI excerpt")
            path = data["path"]
            start, end = data["span"]
            if not all(start <= n <= end for n, _ in data["lines"]):
                raise ValueError("Row outside symbol")
            label = f"{path}:{start}-{end}"
            observed = data.get("observed")
            if receiver is not None:
                if (not isinstance(observed, dict) or observed.get("receiver") != receiver
                        or not re.fullmatch(r"[a-f0-9]{64}", observed.get("trace", ""))):
                    raise ValueError("Missing or invalid observation")
            elif observed is not None:
                raise ValueError("Unexpected observation")
            if at is not None:
                if at_utf16 is not None and data.get("call_site", {}).get("utf16") != at_utf16:
                    raise ValueError("Mismatched call occurrence")
                via = data.get("via")
                scip = data.get("scip") or {}
                standalone = scip.get("status") == "resolved"
                if standalone and not all(re.fullmatch(r"[a-f0-9]{64}", scip.get(k, "")) for k in ("index", "revision")):
                    raise ValueError("Missing SCIP provenance")
                if (data.get("at") != at or not isinstance(via, list) or not (0 if standalone or observed else 1) <= len(via) <= 16
                        or not all(isinstance(s, str) and re.fullmatch(r"[^:\r\n]+:[1-9]\d*", s)
                                   for s in [at, *via])):
                    raise ValueError("Missing or invalid call site")
                label = " -> ".join([at, *via, label])
                if observed:
                    label += " [observed " + receiver + "]"
                if scip:
                    if scip["status"] not in ("confirmed", "resolved", "ignored"):
                        raise ValueError("Unknown SCIP status")
                    label += " [SCIP " + scip["status"] + "]"
            return self._render(path, data["file_sha256"], data["lines"], set(data["fragments"]),
                                label, data["partial"], data["remaining"],
                                data["next_offset"], force)
        except Exception:
            self.reset()
            raise

    def editor(self, path, document, *, first=1, count=36, width=None, force=False):
        """Format an already authorized full text buffer. Use the same decoded text as MCP."""
        self._pending = None
        if not isinstance(document, str) or type(first) is not int or first < 1:
            raise ValueError("Check document and first")
        if type(count) is not int or not 1 <= count <= 512:
            raise ValueError("Check count")
        if width is not None and (type(width) is not int or width < 1):
            raise ValueError("Check width")
        lines = document.split("\n")
        if lines[-1] == "":
            lines.pop()
        rows = list(enumerate(lines[first-1:first-1+count], first))
        if not rows:
            return Delivery("End of document", path, (), 0, "end", None, None)
        fragments = set()
        if width is not None:
            fragments = {n for n, line in rows if len(line) > width}
            rows = [(n, line[:width]) for n, line in rows]
        return self._render(path, _digest(document), rows, fragments,
                            f"{path}:{first}-{rows[-1][0]}", bool(fragments), force=force)
