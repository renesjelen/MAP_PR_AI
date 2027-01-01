"""Emit and verify a bounded visible report from frozen static call claims."""
from __future__ import annotations

import hashlib
import json
import re

from .config import private
from .explore import graph_revision
from .freshness import MODEL, local
from .release import selected, scoped_graph
from .structured_claim import build_claim, verify_claim, verify_uncertain_claim
from .structured_alternatives import normalize

SCHEMA = "projectmap.structured-report.v1"
MAX_BYTES = 2_000_000


def wire(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def issue(identity, reason, action):
    return {"id": identity, "reason": reason, "minimal_action": action}


def _parse(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    if not isinstance(text, str) or len(text.encode("utf8")) > MAX_BYTES:
        raise ValueError("report exceeds byte limit")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite numeric value")))


def _identity(claim_id, role, number):
    return sha(wire([claim_id, role, number]))


def _projection(frozen, revision):
    rows = []
    for raw in frozen:
        claim = _parse(raw)
        row = {k: claim[k] for k in ("claim_id", "evidence_id", "kind", "status",
                                    "confidence", "reason", "selector", "input_digest")}
        row["transitions"] = []
        if claim["status"] == "verified":
            anchors = [("from", claim["from"]), *[("via", hop) for hop in claim["via"]], ("to", claim["to"])]
            for number, (role, anchor) in enumerate(anchors):
                row["transitions"].append({"transition_id": _identity(claim["claim_id"], role, number),
                                           "role": role, "ordinal": number, **anchor})
            row["guards"] = claim["guards"]
        else:
            row["candidates"] = claim["candidates"]
            row["origin"] = claim["from"]
            row["alternatives"] = claim["alternatives"]
            row["unknown_reason"] = claim["unknown_reason"]
        rows.append(row)
    return {"schema": SCHEMA, "graph_revision": revision, "claims": rows}


def _compare(expected, candidate):
    """Report differences against canonical visible claims, not an edited score."""
    out = []
    if not isinstance(candidate, dict) or set(candidate) != set(expected) or candidate.get("schema") != SCHEMA:
        return [issue("report", "invalid_report_shape", "Regenerate canonical report.")]
    if candidate["graph_revision"] != expected["graph_revision"]:
        out.append(issue("report", "snapshot_mismatch", "Regenerate from a fresh verified snapshot."))
    actual = candidate["claims"]
    if not isinstance(actual, list) or not all(isinstance(row, dict) and isinstance(row.get("claim_id"), str) for row in actual):
        return out + [issue("report", "invalid_claim_rows", "Regenerate canonical claim rows.")]
    expected_ids = [r["claim_id"] for r in expected["claims"]]
    actual_ids = [r["claim_id"] for r in actual]
    if len(set(actual_ids)) != len(actual_ids) or any(x not in expected_ids for x in actual_ids):
        out.append(issue("report", "unexpected_or_duplicate_claim", "Remove noncanonical claim rows."))
    if [v for v in actual_ids if v in expected_ids] != [v for v in expected_ids if v in actual_ids]:
        out.append(issue("report", "claim_order_mismatch", "Restore requested claim order."))
    by_id = {r["claim_id"]: r for r in actual}
    for ref in expected["claims"]:
        identity = ref["claim_id"]
        row = by_id.get(identity)
        if row is None:
            out.append(issue(identity, "missing_claim", "Restore the complete required claim."))
            continue
        if {k:v for k,v in row.items() if k != "transitions"} != {k:v for k,v in ref.items() if k != "transitions"}:
            out.append(issue(identity, "claim_metadata_mismatch", "Restore the claim metadata and evidence ID."))
        steps = row.get("transitions")
        if not isinstance(steps, list) or not all(isinstance(step, dict) and isinstance(step.get("transition_id"), str) for step in steps):
            out.append(issue(identity, "invalid_transitions", "Restore required transition records."))
            continue
        ref_ids = [s["transition_id"] for s in ref["transitions"]]
        step_ids = [s["transition_id"] for s in steps]
        if len(set(step_ids)) != len(step_ids) or any(v not in ref_ids for v in step_ids):
            out.append(issue(identity, "unexpected_or_duplicate_transition", "Remove noncanonical transitions."))
        if [v for v in step_ids if v in ref_ids] != [v for v in ref_ids if v in step_ids]:
            out.append(issue(identity, "transition_order_mismatch", "Restore source-derived transition order."))
        actual_steps = {step["transition_id"]:step for step in steps}
        for step in ref["transitions"]:
            step_id = step["transition_id"]
            if step_id not in actual_steps:
                out.append(issue(step_id, "missing_transition", "Restore the required source transition."))
            elif wire(step) != wire(actual_steps[step_id]):
                out.append(issue(step_id, "transition_evidence_mismatch", "Restore its exact path, range and witness."))
    # Canonical serialization catches JSON scalar type distinctions such as true/1.
    if not out and wire(candidate) != wire(expected):
        out.append(issue("report", "noncanonical_report", "Regenerate canonical report."))
    return out


def _selectors(g, values):
    if not isinstance(values, list) or not 1 <= len(values) <= 16:
        raise ValueError("sites must contain 1-16 exact path:line:spelling selectors")
    result = []
    for item in values:
        if not isinstance(item, str) or len(item) > 1024:
            raise ValueError("invalid call selector")
        match = re.fullmatch(r"([^:\r\n]+\.py):([1-9][0-9]{0,8}):([^\r\n]+)", item)
        if not match:
            raise ValueError("expected exact path.py:line:spelling selector")
        path, line, spelling = match.groups()
        if private(path) or "file:"+path not in g.nodes:
            raise ValueError("selector unavailable in authorized snapshot")
        result.append((path, int(line), normalize(spelling)))
    if len(set(result)) != len(result):
        raise ValueError("duplicate call selector")
    return result


def structured_report(g, args):
    """Read-only handler; active-authority report provenance is not yet established."""
    from .scope import guard_call
    return guard_call(g.root, "structured_report", args, structured_report,
                      lambda: _structured_report_unscoped(g, args))


def _structured_report_unscoped(g, args):
    if set(args) - {"sites", "mode", "draft", "repair", "profile", "observations_json"}:
        raise ValueError("unknown structured report argument")
    mode = args.get("mode", "verify")
    repair = args.get("repair", True)
    if mode not in ("verify", "navigate") or type(repair) is not bool:
        raise ValueError("invalid report mode or repair")
    original = g
    profile = None
    if local(g.root, MODEL).is_file() or g.data.get("source", {}).get("metadata", {}).get(MODEL):
        profile, info = selected(g, args)
        g = scoped_graph(g, info)
    elif "profile" in args:
        raise ValueError("release profile unavailable")
    selectors = _selectors(g, args.get("sites"))
    costs = {"claim_builds": 0, "claim_verify_calls": 0, "report_checks": 0,
             "checked_utf8_bytes": 0, "repair_attempts": 0, "model_calls": 0}
    history = []

    def emit(report, diagnostics, status):
        result = {"status": status, "profile": profile, "report": report, "diagnostics": diagnostics,
                  "attempts": history, "cost": costs, "report_digest": sha(wire(report)) if report is not None else None}
        if report is not None and 'observations_json' in args:
            from .semantic_crosscheck import compare
            raw=args['observations_json']
            if not isinstance(raw,str) or len(raw.encode('utf8'))>128000:
                raise ValueError('Semantic observation limit')
            observations = _parse(raw)
            if isinstance(observations, dict):
                from .lsp_observations import compare_lsp
                cross = compare_lsp(g, report, observations)
                if graph_revision(g, check_disk=True) != report["graph_revision"]:
                    raise ValueError("Source snapshot changed during external observation comparison")
            else:
                cross = compare(report, observations)
            result['crosscheck']=cross
            if cross['uncompared'] or any(r['status']!='MATCH' for r in cross['observations']):
                status='rejected' if mode=='verify' else 'warning'
                result['status']=status
        text = wire(result)
        # Exact wire delivered by CLI/MCP is the object checked here.
        decoded = _parse(text)
        if wire(decoded) != text or decoded["report"] != report:
            raise ValueError("report serialization mismatch")
        if status == "rejected":
            raise ValueError(text)
        return text

    def stale():
        return emit(None, [issue("report", "snapshot_or_source_unavailable",
                                "Refresh authorized saved source; rebuild and verify.")],
                    "rejected" if mode == "verify" else "warning")

    try:
        revision = graph_revision(g, check_disk=True)
        frozen = []
        unresolved = []
        for path, number, spelling in selectors:
            costs["claim_builds"] += 1
            claim = build_claim(g, path, number, spelling)
            if claim["graph_revision"] != revision:
                return stale()
            if claim["status"] == "verified":
                costs["claim_verify_calls"] += 1
                claim = verify_claim(g, claim)
            else:
                costs["claim_verify_calls"] += 1
                claim = verify_uncertain_claim(g, claim)
                unresolved.append(issue(claim["claim_id"], claim["reason"],
                                        "Resolve the exact source binding; do not assert a target."))
            frozen.append(wire(claim))
        if graph_revision(g, check_disk=True) != revision:
            return stale()
        if profile is not None:
            selected(original, args)
    except (ValueError, KeyError, OSError, SyntaxError, RecursionError):
        return stale()

    frozen = tuple(frozen)
    expected = _projection(frozen, revision)
    expected_wire = wire(expected)
    if len(expected_wire.encode("utf8")) > MAX_BYTES // 2:
        return emit(None, [issue("report", "report_byte_limit", "Use a smaller set of source selectors.")],
                    "rejected" if mode == "verify" else "warning")

    def check(text):
        costs["report_checks"] += 1
        costs["checked_utf8_bytes"] += len(text.encode("utf8"))
        try:
            candidate = _parse(text)
            diagnostics = _compare(expected, candidate)
        except (ValueError, TypeError, RecursionError):
            diagnostics = [issue("report", "invalid_report_encoding", "Regenerate canonical report.")]
        history.append({"attempt": costs["report_checks"], "input_digest": sha(text),
                        "issues": diagnostics})
        return diagnostics

    draft = args.get("draft", expected_wire)
    if not isinstance(draft, str) or len(draft.encode("utf8")) > MAX_BYTES:
        raise ValueError("invalid or oversized report draft")
    diagnostics = check(draft)
    if diagnostics and repair:
        # Exactly one repair, from immutable verified source records, not model text.
        costs["repair_attempts"] += 1
        diagnostics = check(expected_wire)

    if diagnostics:
        # Do not publish a rejected draft as supported navigation.
        return emit(None, diagnostics + unresolved, "rejected" if mode == "verify" else "warning")

    # The canonical visible report is itself validated, regardless of draft formatting.
    # No claim or report contents are changed after this final binding.
    if wire(_parse(expected_wire)) != expected_wire:
        raise ValueError("noncanonical expected report")
    try:
        if graph_revision(g, check_disk=True) != revision:
            return stale()
        if profile is not None:
            selected(original, args)
    except (ValueError, KeyError, OSError):
        return stale()
    if unresolved and mode == "verify":
        return emit(None, unresolved, "rejected")
    return emit(_parse(expected_wire), unresolved, "warning" if unresolved else "verified")

