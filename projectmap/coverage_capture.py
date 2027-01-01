"""Normalize an explicitly supplied pytest phase/line capture without execution."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import re

from . import coverage_ledger as ledger

SCHEMA="projectmap.pytest-phase-lines.v1"
MAX_OBSERVATIONS=8000


def outcome(phases):
    if any(phases.get(k) in ("FAIL","ERROR") for k in ("setup","teardown")):
        return "ERROR"
    if phases.get("call") in ("FAIL","ERROR"):return phases["call"]
    for value in ("XPASS","XFAIL","SKIP"):
        if value in phases.values():return value
    return "PASS" if set(phases)==ledger.PHASES and all(v=="PASS" for v in phases.values()) else "UNKNOWN"


def normalize(root,artifact,expected_sha,out):
    root=Path(root).resolve(strict=True)
    raw=ledger.read(Path(artifact))
    ledger.need(ledger.sha(raw)==ledger.digest(expected_sha),"capture digest mismatch")
    data=ledger.decode(raw)
    ledger.need(isinstance(data,dict) and set(data)=={
        "schema","status","run_id","captured_at","capture_revision","collector","source_files","reports","observations"}
        and data["schema"]==SCHEMA and data["status"]=="COMPLETE")
    run=data["run_id"]; date=data["captured_at"]; revision=data["capture_revision"]
    ledger.need(isinstance(run,str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,256}",run))
    ledger.need(datetime.fromisoformat(date).tzinfo is not None)
    ledger.need(revision=="UNKNOWN" or isinstance(revision,str) and re.fullmatch("[a-f0-9]{40,64}",revision))
    collector=data["collector"]
    ledger.need(isinstance(collector,dict) and set(collector)=={"name","pytest","python","scope"}
                and collector["name"]=="projectmap-pytest-phase-trace" and collector["scope"]=="single_process_current_thread"
                and all(isinstance(collector[k],str) and re.fullmatch(r"[A-Za-z0-9.+_-]{1,60}",collector[k]) for k in ("pytest","python")))
    pins=data["source_files"]
    ledger.need(isinstance(pins,dict) and 1<=len(pins)<=4096
                and len({ledger.path_name(p).casefold() for p in pins})==len(pins))
    # Scope is the ordinary current configured project, not arbitrary supplied paths.
    from .config import load_config_public
    from .context import tracked_files
    from .scope import authority,_public_stamp
    cfg=load_config_public(root); public=_public_stamp(root)
    ledger.need(authority(root,cfg) is None,"capture normalization requires ordinary local scope")
    visible=set(tracked_files(root,config=cfg))
    ledger.need(set(pins)<=visible,"capture paths outside current scope")
    states={}
    for path,pin in pins.items():
        ledger.digest(pin)
        content=ledger.read(root/path)
        ledger.need(ledger.sha(content)==pin,"source changed since capture")
        states[path]={"status":"VERIFIED","line_count":len(content.splitlines())}
    reports={}
    ledger.need(isinstance(data["reports"],list) and 1<=len(data["reports"])<=12000)
    for r in data["reports"]:
        ledger.need(isinstance(r,dict) and set(r)=={"nodeid","phase","outcome","duration_ms"})
        node=r["nodeid"]; ph=r["phase"]; value=r["outcome"]; ms=r["duration_ms"]
        ledger.need(ledger.node_path(node) in pins and ph in ledger.PHASES and value in ledger.OUTCOMES
                    and type(ms) is int and 0<=ms<=86400000)
        report=reports.setdefault(node,{"phase_outcomes":{},"phase_durations_ms":{}})
        ledger.need(ph not in report["phase_outcomes"],"duplicate test phase")
        report["phase_outcomes"][ph]=value;report["phase_durations_ms"][ph]=ms
    for report in reports.values():
        report["outcome"]=outcome(report["phase_outcomes"])
    capture_manifest={"schema":1,"run_id":run,"captured_at":date,"capture_revision":revision,
                      "source_files":pins,"collector":collector}
    capsha=ledger.sha(ledger.packed(capture_manifest))
    manifest=dict(capture_manifest,capture_manifest_sha256=capsha,artifacts={"coverage":{"sha256":expected_sha}})
    mraw=ledger.packed(manifest);msha=ledger.sha(mraw)
    rows=[];seen=set()
    ledger.need(isinstance(data["observations"],list) and len(data["observations"])<=MAX_OBSERVATIONS)
    for obs in data["observations"]:
        ledger.need(isinstance(obs,dict) and set(obs)=={"nodeid","phase","source_path","line"})
        node=obs["nodeid"];ph=obs["phase"];path=ledger.path_name(obs["source_path"]);line=obs["line"]
        ledger.need(node in reports and ph in reports[node]["phase_outcomes"] and path in pins
                    and type(line) is int and 0<line<=states[path]["line_count"])
        key=(node,ph,path,line);ledger.need(key not in seen);seen.add(key)
        report=reports[node]
        rows.append(dict(kind="line_executed",source_path=path,source_sha256=pins[path],line=line,nodeid=node,
            phase=ph,phase_outcome=report["phase_outcomes"][ph],test_outcome=report["outcome"],
            phase_duration_ms=report["phase_durations_ms"][ph],run_id=run,captured_at=date,
            manifest_sha256=msha,capture_manifest_sha256=capsha,coverage_sha256=expected_sha,
            source_status="VERIFIED",attribution="EXACT",assertion_or_business_rule_verified=False))
    result=dict(schema=1,run_id=run,captured_at=date,capture_revision=revision,collector=collector,
        capture_manifest_sha256=capsha,manifest_sha256=msha,source_digest=ledger.sha(ledger.packed(pins)),
        source_files=states,test_reports=reports,observations=rows,suggested_static_tests=[],business_rule_verified=False)
    ledger.validate(result,manifest)
    ledger.need(public==_public_stamp(root) and all(ledger.source_hash(root,p)==h for p,h in pins.items()),
                "source or scope changed during normalization")
    payload=ledger.packed(result)
    ledger.need(len(payload)<ledger.MAX_BYTES//2,"normalized evidence exceeds safe import size")
    target=ledger.safe_chain(Path(out).absolute(),missing=True)
    target.mkdir(exist_ok=False)
    a=target/"imported.json";m=target/"normalized-manifest.json"
    with a.open("xb") as h:h.write(payload)
    with m.open("xb") as h:h.write(mraw)
    return {"status":"NORMALIZED","artifact":str(a),"sha256":ledger.sha(payload),"manifest":str(m),
            "manifest_sha256":msha,"raw_capture_sha256":expected_sha,"test_count":len(reports),
            "observations":len(rows),"independent_attestation":False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",required=True);parser.add_argument("--artifact",required=True)
    parser.add_argument("--sha256",required=True);parser.add_argument("--output",required=True)
    args=parser.parse_args()
    print(json.dumps(normalize(args.root,args.artifact,args.sha256,args.output),ensure_ascii=False))


if __name__=="__main__":
    main()
