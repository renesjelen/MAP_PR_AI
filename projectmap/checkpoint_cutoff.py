"""Record the actual handoff switch frontier, without collecting transcripts.

A digest fence protects the immutable published generation: newer worklog,
source, graph or check evidence is not silently included in a past checkpoint.
"""
from __future__ import annotations

import re
from . import worklog
from .config import load_config
from .freshness import local, sha, RECEIPT
from .release import require, valid_sha
from .scope import _public_stamp

SCHEMA="projectmap.handoff-cutoff.v1"
MAX_EVENTS=2048
_EVENT=re.compile(r"\d{8}T\d{12}_[a-f0-9]{8}_(?:plan|review|handoff|proposal)\.json")


def _stamp_file(root,path,limit=4_000_000):
    f=local(root,path)
    if not f.exists():return None
    require(f.is_file() and f.stat().st_size<=limit,"Checkpoint evidence unavailable")
    return sha(f)


def _events(root,task,skip_handoff=None):
    home=worklog.folder(root,task)
    paths=sorted(p for p in home.iterdir() if _EVENT.fullmatch(p.name)) if home.is_dir() else []
    require(len(paths)<=MAX_EVENTS,"Checkpoint worklog event budget exceeded")
    if skip_handoff is not None:
        handoffs=[p for p in paths if p.name.endswith("_handoff.json")]
        require(handoffs and worklog.read_entry(root,handoffs[-1])==skip_handoff,"Checkpoint handoff generation changed")
        paths.remove(handoffs[-1])
    rows=[]
    for p in paths:
        h=_stamp_file(root,p.relative_to(root).as_posix())
        require(valid_sha(h),"Checkpoint record unavailable")
        rows.append((p.name,h))
    return {"event_count":len(rows),"event_prefix_sha256":worklog.digest(rows)}


def identity(root,task,skip_handoff=None):
    public=_public_stamp(root)
    require(public[1] is None,"Checkpoint cutoff requires ordinary scope")
    cfg=load_config(root)
    home=worklog.folder(root,task)
    evidence=_stamp_file(root,(home/"evidence.json").relative_to(root).as_posix())
    plan=worklog.latest(root,task,"plan")
    review=worklog.latest(root,task,"review")
    result=dict(source_snapshot=worklog.snapshot(root),
        plan_digest=worklog.digest(plan) if plan else None,
        review_digest=worklog.digest(review) if review else None,
        evidence_sha256=evidence,graph_sha256=_stamp_file(root,cfg.graph,1_000_000_000),
        map_receipt_sha256=_stamp_file(root,RECEIPT),**_events(root,task,skip_handoff))
    require(public==_public_stamp(root),"Checkpoint scope changed")
    return result


def seal(root,task,value,inputs):
    # Caller holds the task writer lock, used also by the check runner.
    before=identity(root,task)
    require(value.get("review_digest")==before["review_digest"],"Review changed before checkpoint")
    completion=worklog.completion(root,task)
    require(completion["snapshot"]==before["source_snapshot"] and completion["review_digest"]==before["review_digest"],
            "Source or review changed before checkpoint")
    status=completion["statuses"]
    if "blockers" in value:
        require(value["blockers"]==completion["blockers"],"Checks changed before checkpoint")
    from .continuity import previous, source_delta
    plan=worklog.latest(root,task,"plan")
    initial=previous(root,plan) if plan else None
    current=previous(root,{"task":task,"inputs":inputs})
    diff=source_delta(initial,current,current.get("authored_map")) if initial else None
    changes={k:len(diff.get(k,[])) for k in ("added","removed","modified","map_refresh")} if diff else None
    require(identity(root,task)==before,"Checkpoint frontier changed while reading")
    return {"schema":SCHEMA,"inputs":inputs,"identity":before,
            "checks_at_switch":status,"changes_at_switch":changes,
            "first_meaningful_edit_at":"UNKNOWN",
            "execution_verified":False}


def inspect(root,task,handoff):
    if not handoff:
        return {"status":"NO_HANDOFF","next_tool":"checkpoint-task"}
    fence=handoff["data"].get("cutoff")
    if fence is None:
        return {"status":"LEGACY_NOT_SEALED","next_tool":"checkpoint-task"}
    try:
        required={"schema","inputs","identity","checks_at_switch","execution_verified"}
        require(isinstance(fence,dict) and required<=set(fence)<=required|{"changes_at_switch","first_meaningful_edit_at"}
                and fence["schema"]==SCHEMA and fence["inputs"]==handoff["inputs"] and fence["execution_verified"] is False
                and isinstance(fence["checks_at_switch"],dict),"Invalid checkpoint cutoff")
        stored=fence["identity"]
        live=identity(root,task,skip_handoff=handoff)
        require(isinstance(stored,dict) and set(stored)==set(live)
                and type(stored["event_count"]) is int and 0<=stored["event_count"]<=MAX_EVENTS
                and all(valid_sha(stored[k]) for k in ("source_snapshot","event_prefix_sha256"))
                and all(stored[k] is None or valid_sha(stored[k]) for k in (
                    "plan_digest","review_digest","evidence_sha256","graph_sha256","map_receipt_sha256")),
                "Invalid checkpoint identity")
        counts=fence.get("changes_at_switch")
        require(counts is None or isinstance(counts,dict) and set(counts)=={"added","removed","modified","map_refresh"}
                and all(type(n) is int and n>=0 for n in counts.values()),"Invalid checkpoint delta")
        checks=fence["checks_at_switch"]
        allowed={"PASS","FAIL","BLOCKED","NOT RUN","INVALID EVIDENCE"}
        require(len(checks)<=2048 and all(isinstance(k,str) and isinstance(v,str) and v in allowed for k,v in checks.items()),
                "Invalid checkpoint check statuses")
        reasons=[key for key in live if stored[key]!=live[key]]
        if not {"plan_digest","review_digest"}.intersection(reasons):
            plan=worklog.latest(root,task,"plan")
            review=worklog.latest(root,task,"review")
            declared={**(plan or {}).get("data",{}).get("required",{}),**(review or {}).get("data",{}).get("required",{})}
            require(set(checks)==set(declared),"Invalid checkpoint check contract")
        else:
            # A changed scope/review cannot expose an obsolete check ID.
            checks={}
        # Do not publish any later result as if observed at the earlier switch.
        return dict(status="STALE" if reasons else "CURRENT",reasons=reasons,
                    cutoff_record_digest=worklog.digest(handoff),observed_at=handoff["at"],
                    observed_event_count=stored["event_count"],
                    source_snapshot_at_switch=stored["source_snapshot"],
                    evidence_sha256_at_switch=stored["evidence_sha256"],
                    event_prefix_sha256=stored["event_prefix_sha256"],
                    checks_at_switch=checks,
                    changes_at_switch=counts,
                    first_meaningful_edit_at="UNKNOWN",
                    execution_verified=False,authorizes_completion=False,
                    next_tool="checkpoint-task" if reasons else "task_resume")
    except (ValueError,OSError,TypeError,KeyError):
        return {"status":"UNAVAILABLE","next_tool":"checkpoint-task","execution_verified":False}
