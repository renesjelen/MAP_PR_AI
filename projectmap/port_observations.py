"""Compare ordered, externally recorded port observations (never executes project code)."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compare(plan_path, left_path, right_path):
    plan_path,left_path,right_path=map(Path,(plan_path,left_path,right_path))
    if left_path.resolve()==right_path.resolve():
        raise ValueError("use separate observation files")
    hashes=[sha(p) for p in (plan_path,left_path,right_path)]
    plan,left,right=[json.loads(p.read_text(encoding="utf-8-sig")) for p in (plan_path,left_path,right_path)]
    expected_steps=[tuple(x) for x in plan["steps"]]
    if not expected_steps or len(set(expected_steps))!=len(expected_steps) or any(
        len(x)!=2 or not all(isinstance(y,str) and y for y in x) for x in expected_steps
    ):
        raise ValueError("invalid or duplicate planned steps")
    input_path=(plan_path.parent/plan["input"]).resolve()
    if not input_path.is_relative_to(plan_path.parent.resolve()) or sha(input_path)!=plan["input_sha256"]:
        raise ValueError("input file digest mismatch")
    inputs=json.loads(input_path.read_text(encoding="utf-8-sig"))
    seed_path=(input_path.parent/inputs["seed_db"]).resolve()
    if not seed_path.is_relative_to(input_path.parent.resolve()) or sha(seed_path)!=inputs["seed_db_sha256"]:
        raise ValueError("initial database digest mismatch")
    builds=[]
    for observation,path in ((left,left_path),(right,right_path)):
        if observation["plan_sha256"] != hashes[0]:
            raise ValueError("plan digest mismatch")
        if observation["input_sha256"]!=plan["input_sha256"] or observation["initial_db_sha256"]!=inputs["seed_db_sha256"]:
            raise ValueError("input mismatch")
        # A pinned build file relative to the observation; no traversal.
        build=(path.parent/observation["build"]).resolve()
        if not build.is_relative_to(path.parent.resolve()) or sha(build)!=observation["build_sha256"]:
            raise ValueError("build mismatch")
        builds.append((build,observation["build_sha256"]))
        if [(s["case"],s["step"]) for s in observation["steps"]] != expected_steps:
            raise ValueError("step coverage/order mismatch")
    differences=[]
    for a,b in zip(left["steps"],right["steps"]):
        keys={"http","rows","relations","files","side_effects"}
        if set(a["observed"])!=keys or set(b["observed"])!=keys:
            raise ValueError("incomplete observations")
        for value in (a["observed"],b["observed"]):
            if (not isinstance(value["rows"],list) or not isinstance(value["relations"],list)
                or not isinstance(value["files"],dict) or not isinstance(value["http"],list)
                or type(value["side_effects"]) is not int or value["side_effects"]<0
                or any(not isinstance(k,str) or not isinstance(v,str) or not re.fullmatch(r"[a-f0-9]{64}",v) for k,v in value["files"].items())):
                raise ValueError("invalid observation fields")
        diff={key:{"reference":a["observed"][key],"candidate":b["observed"][key]}
              for key in sorted(keys) if a["observed"][key]!=b["observed"][key]}
        if diff:
            differences.append({"case":a["case"],"step":a["step"],"differences":diff})
    if hashes!=[sha(p) for p in (plan_path,left_path,right_path)] or sha(input_path)!=plan["input_sha256"] or sha(seed_path)!=inputs["seed_db_sha256"] or any(sha(p)!=h for p,h in builds):
        raise ValueError("observations changed during comparison")
    return {"ok":not differences,"identical_build":left["build_sha256"]==right["build_sha256"],
            "first_divergence":differences[0] if differences else None,"differences":differences,
            "steps":len(left["steps"]),"input_hashes":hashes,"observations_only":True}


if __name__=="__main__":
    result=compare(*sys.argv[1:])
    print(json.dumps(result,sort_keys=True,ensure_ascii=False))
    raise SystemExit(0 if result["ok"] else 1)
