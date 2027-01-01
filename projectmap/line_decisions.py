"""Source-bound, explicitly authored line/decision associations.

A note declares an association; it never proves the author's identity, intent,
approval, or execution. Only referenced current notes are read. No commands
from notes are invoked.
"""
from __future__ import annotations

import hashlib
import json
import re

from . import worklog
from .freshness import local, sha
from .release import valid_sha

SCHEMA="projectmap.line-decision.v1"
MAX_NOTE_BYTES=2_000_000
MAX_RANGE=500
KINDS={"goal","constraint","rejected_option","failed_hypothesis","rejection_reason","decision"}


def strict_json(value):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError("duplicate key")
            result[k]=v
        return result
    return json.loads(value,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError("nonfinite")))


def read_pinned(root,path,expected):
    f=local(root,path)
    if not f.is_file() or f.stat().st_size>MAX_NOTE_BYTES:
        return None
    with f.open("rb") as h:
        raw=h.read(MAX_NOTE_BYTES+1)
    if len(raw)>MAX_NOTE_BYTES or hashlib.sha256(raw).hexdigest()!=expected:
        return None
    return raw.decode("utf-8-sig").splitlines()


def validate(value,task):
    if not isinstance(value,dict) or set(value)!={"schema","task","path","lines","source_sha256","commit","refs","check_ids"}:
        return False
    if value["schema"]!=SCHEMA or value["task"]!=task or not isinstance(value["path"],str):
        return False
    span=value["lines"]
    if not (isinstance(span,list) and len(span)==2 and all(type(x) is int for x in span)
            and 0<span[0]<=span[1]<=span[0]+MAX_RANGE-1):
        return False
    if not valid_sha(value["source_sha256"]) or not isinstance(value["commit"],str) or not re.fullmatch("[a-f0-9]{40,64}",value["commit"]):
        return False
    refs=value["refs"]
    if not isinstance(refs,dict) or not set(refs)<=KINDS or not all(type(v) is int and v>0 for v in refs.values()):
        return False
    checks=value["check_ids"]
    return (isinstance(checks,list) and len(checks)<=32 and all(isinstance(k,str) and 0<len(k)<=160 for k in checks)
            and len(set(checks))==len(checks))


def verification(root,task,plan,review,handoff,checks,target):
    if not review or review["data"].get("plan_digest")!=worklog.digest(plan) or handoff["data"].get("review_digest")!=worklog.digest(review):
        return {"status":"UNKNOWN","reason":"review_not_bound","checks":[]}
    declared={**plan["data"].get("required",{}),**review["data"].get("required",{})}
    contracts={**plan["data"].get("check_commands",{}),**review["data"].get("check_commands",{})}
    try:
        state=worklog.completion(root,task)
    except (ValueError,OSError,KeyError,TypeError):
        return {"status":"UNKNOWN","reason":"completion_unavailable","checks":[]}
    if not state["map_verified"] or state["review_digest"]!=worklog.digest(review) or state["blockers"] and any(
            x in state["blockers"] for x in ("different_sources","different_plan","scope_review_required","map_not_verified")):
        return {"status":"UNKNOWN","reason":"review_or_snapshot_not_current","checks":[]}
    rows=[]
    for check in checks:
        if check not in declared:
            # Do not echo arbitrary note values as a registered check ID.
            rows.append({"status":"UNKNOWN","reason":"undeclared_check"})
            continue
        status=state["statuses"].get(check,"NOT RUN")
        receipt=state["log_receipts"].get(check,{})
        bound=(status=="PASS" and receipt.get("bound") is True
                and receipt.get("review_digest")==state["review_digest"]
                and receipt.get("snapshot")==state["snapshot"]
                and valid_sha(receipt.get("artifact_sha256")))
        contract=contracts.get(check,{})
        dependencies=contract.get("dependencies",[]) if isinstance(contract,dict) else []
        # A current passing check can still be unrelated to the selected source.
        rows.append({"id":check,"status":status,"bound":bound,
                     "source_dependency_declared":isinstance(dependencies,list) and target in dependencies,
                     "runner_recorded":bound and receipt.get("runner_recorded") is True,
                     "artifact_sha256":receipt.get("artifact_sha256") if bound else None})
    return {"status":"CURRENT_RECORDED_PASS" if rows and all(r.get("runner_recorded") and r.get("source_dependency_declared") for r in rows) else "UNKNOWN",
            "checks":rows,"review_digest":state["review_digest"],"snapshot":state["snapshot"],
            "scope":"selected_declared_checks","execution_attested":False,"independent_acceptance":False}


def associations(root,task,plan,review,handoff,snapshot,files,cfg,*,path=None,line=None,commit=None,include_checks=True):
    """Project only references pinned by the same handoff snapshot.

    files is a mapping of current authorized paths to raw SHA-256 values.
    In a line lookup the current git blame commit is also mandatory.
    """
    from .transfer import references
    from .handoff_bundle import safe_text
    from .scope import authority
    if authority(root,cfg) is not None or not plan or not handoff or not snapshot:
        return []
    visible=references(handoff,files,cfg)
    current=[r for r in visible if r["currentness"]=="CURRENT_REFERENCE"
             and snapshot.get("files",{}).get(r["path"])==r["sha256"]]
    result=[]
    requested=set(plan["data"].get("requested",[]))
    for ref in current:
        if ref["kind"]!="decision":
            continue
        try:
            note=read_pinned(root,ref["path"],ref["sha256"])
            if not note or ref["line"]>len(note):
                continue
            marker="[map:"+task+":decision] "
            raw=note[ref["line"]-1]
            if not raw.startswith(marker) or safe_text(raw) is None:
                continue
            value=strict_json(raw[len(marker):])
            if not validate(value,task):
                continue
            target=value["path"]
            if (target not in requested or target not in files or cfg.is_ignored(target)
                    or files[target]!=value["source_sha256"]
                    or snapshot.get("files",{}).get(target)!=value["source_sha256"]):
                continue
            if path is not None and (target!=path or not value["lines"][0]<=line<=value["lines"][1] or value["commit"]!=commit):
                continue
            source=read_pinned(root,target,value["source_sha256"])
            if source is None or value["lines"][1]>len(source):
                continue
            supporting={}
            for kind,n in value["refs"].items():
                hits=[r for r in current if r["kind"]==kind and r["path"]==ref["path"]
                      and r["line"]==n and r["sha256"]==ref["sha256"]]
                if len(hits)==1 and n<=len(note) and n!=ref["line"] and safe_text(note[n-1]) is not None:
                    supporting[kind]={k:hits[0][k] for k in ("kind","path","line","sha256","record_digest")}
            missing=sorted({"goal","constraint","decision","rejection_reason"}-supporting.keys())
            if not {"failed_hypothesis","rejected_option"} & supporting.keys():
                missing.append("rejected_hypothesis")
            # A pointer to an authored option is not a generated explanation.
            row=dict(task=task,path=target,declared_lines=value["lines"],source_sha256=value["source_sha256"],
                     declared_commit=value["commit"],line_blame_matches=path is not None,
                     status="EXPLICIT_AUTHORED_ASSOCIATION" if path is not None else "CURRENT_DECLARATION_NEEDS_LINE_BLAME",
                     association_id=worklog.digest([ref["record_digest"],ref["line"],value]),
                     decision={k:ref[k] for k in ("kind","path","line","sha256","record_digest")},
                     supporting_references=supporting,missing_references=missing,
                     checkpoint=handoff["inputs"],plan_digest=worklog.digest(plan),
                     review_digest=worklog.digest(review) if review else None,
                     historical_intent="UNKNOWN",author_approval="UNKNOWN",runtime_verified=False,
                     next_step="Read the pinned authored references and review the recorded check; missing rationale remains unknown.")
            if include_checks:
                row["verification"]=verification(root,task,plan,review,handoff,value["check_ids"],target)
            else:
                row["verification"]={"status":"UNKNOWN","reason":"use_explain_line_for_current_bound_checks"}
            if (sha(local(root,ref["path"]))!=ref["sha256"] or sha(local(root,target))!=value["source_sha256"]
                    or worklog.latest(root,task,"plan")!=plan or worklog.latest(root,task,"review")!=review
                    or worklog.latest(root,task,"handoff")!=handoff):
                continue
            result.append(row)
        except (ValueError,OSError,UnicodeError,TypeError,KeyError,RecursionError):
            # No external source path or note prose is included in diagnostics.
            continue
    return result
