"""Conservative identity ledger for owner/agent-written generated-row annotations.

A name, basename, equal body, or moved path never proves identity. A current row
with the same proven anchor remains bound across body edits; absent/ambiguous
anchors remain explicitly unresolved. Exact previous source identity+bytes
can restore a retired location. Private ledger is part of primary publication.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path

LEDGER = ".projectmap/private-sessions/row-annotations.json"
ADOPTION = ".projectmap/annotation-adoption.json"
SCHEMA = 4
MAX_BYTES = 8_000_000
SECTIONS = frozenset({"subsystems","routes","tables","env","services","interface","modules"})
ID_RE = re.compile(r"^ann:[0-9a-f]{64}$")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
        separators=(",",":")).encode("utf8")).hexdigest()

def serialize(records):
    rows=sorted(records,key=lambda r:r["id"])
    payload={"schema":SCHEMA,"records":rows}
    text=json.dumps({**payload,"checksum":digest(payload)},ensure_ascii=False,sort_keys=True,indent=2)+"\n"
    if len(text.encode("utf8"))>MAX_BYTES:raise ValueError("Annotation ledger exceeds size limit; no replacement")
    return text

def load(path):
    if not path.is_file():return []
    if path.stat().st_size>MAX_BYTES:raise ValueError("Annotation ledger exceeds size limit; no replacement")
    value=json.loads(path.read_text("utf8"))
    if not isinstance(value,dict) or set(value)!={"schema","records","checksum"} or value["schema"] not in (1,2,3,SCHEMA) or not isinstance(value["records"],list):
        raise ValueError("Invalid annotation ledger; no replacement")
    if value["checksum"]!=digest({"schema":value["schema"],"records":value["records"]}):
        raise ValueError("Annotation ledger checksum mismatch; no replacement")
    ids=set()
    for r in value["records"]:
        expected={"id","section","key","text","anchor","status","reason"}
        if value["schema"]>=2:expected.add("known_hashes")
        if value["schema"]>=3:expected.add("provenance")
        if value["schema"]>=4:expected.add("adoption_proof")
        if not isinstance(r,dict) or set(r)!=expected:
            raise ValueError("Invalid annotation record")
        if not isinstance(r["id"],str) or not ID_RE.fullmatch(r["id"]) or r["id"] in ids:
            raise ValueError("Duplicate or invalid annotation identity")
        if r["section"] not in SECTIONS or not all(isinstance(r[k],str) for k in ("key","text","reason")) or not r["text"]:
            raise ValueError("Invalid annotation text or section")
        if r["status"] not in ("bound","unresolved","retired"):
            raise ValueError("Invalid annotation state")
        check_anchor(r["anchor"])
        if value["schema"]==1:r["known_hashes"]=[r["anchor"]["hashes"]] if r["anchor"]["proven"] else []
        if value["schema"]<3:r["provenance"]="current_surface" if r["anchor"]["proven"] else "unverified"
        if r["provenance"] not in ("current_surface","pinned_legacy_adoption","unverified"):
            raise ValueError("Invalid annotation provenance")
        if value["schema"]<4:
            if r["provenance"]=="pinned_legacy_adoption":
                # The pre-release schema made a claim without retaining the
                # original declaration; never invent or silently renew proof.
                raise ValueError("Legacy annotation ledger lacks its original adoption proof; no replacement")
            r["adoption_proof"]=None
        check_adoption_proof(r)
        check_history(r)
        ids.add(r["id"])
    return value["records"]

def check_adoption_proof(record):
    proof=record["adoption_proof"]
    if proof is None:
        if record["provenance"]=="pinned_legacy_adoption":
            raise ValueError("Legacy annotation proof is missing")
        return
    if (record["provenance"] not in ("pinned_legacy_adoption","unverified")
            or not isinstance(proof,dict)
            or set(proof)!={"schema","checksum","map_sha256","scope_sha256","manifest_sha256"}
            or proof["schema"]!=2
            or any(not isinstance(proof[k],str) or not HASH_RE.fullmatch(proof[k])
                   for k in ("checksum","map_sha256","scope_sha256","manifest_sha256"))):
        raise ValueError("Invalid legacy annotation proof")


def check_anchor(a):
    if not isinstance(a,dict) or set(a)!={"paths","nodes","identity","hashes","proven"}:
        raise ValueError("Invalid annotation anchor")
    if type(a["proven"]) is not bool or not isinstance(a["paths"],list) or not isinstance(a["nodes"],list) or not isinstance(a["hashes"],dict):
        raise ValueError("Invalid annotation anchor")
    if not all(isinstance(p,str) for p in a["paths"]+a["nodes"]) or set(a["hashes"])!=set(a["paths"]):
        raise ValueError("Invalid annotation paths")
    if not isinstance(a["identity"],str) or not HASH_RE.fullmatch(a["identity"]):
        raise ValueError("Invalid annotation anchor identity")
    if any(v is not None and (not isinstance(v,str) or not HASH_RE.fullmatch(v)) for v in a["hashes"].values()):
        raise ValueError("Invalid annotation source hash")
    if a["proven"] and (not a["paths"] or any(v is None for v in a["hashes"].values())):
        raise ValueError("Unproved annotation anchor")

def manual_rows(text):
    """Preserve each occurrence, including ambiguous generated keys."""
    from .scaffold import _blocks,ROW_KEY,is_unfinished
    result=[]
    for section,(start,end) in _blocks(text or "").items():
        if section not in SECTIONS:continue
        for line in (text or "")[start:end].splitlines():
            match=ROW_KEY.match(line)
            if not match:continue
            key=match.group(1).replace("\\|","|")
            cells=re.split(r"(?<!\\)\|",line.strip().strip("|"))
            desc=cells[-1].strip().replace("\\|","|")
            result.append((section,key,None if is_unfinished(desc) else desc))
    return result

def route_key(n):
    k=n["id"][len("route:"):] if n.get("framework")=="aiohttp" else n["label"]
    if n.get("contract") and " [" in n["id"]:
        k=n["label"]+" ["+str(n.get("path"))+"::"+str(n.get("handler"))+"]"
    return k

def anchors(graph,cfg,*,with_membership=False):
    """Match the same section keys as scaffold; multiple indistinguishable rows stay ambiguous."""
    from .scaffold import build_sections,Index
    ix=Index(graph or {})
    files={n["path"]:n for n in ix.nodes.values() if n["kind"]=="file"}
    counts=Counter((s.id,k) for s in build_sections(graph or {},cfg)
                   for k,_,_ in s.rows+[r for rr in (s.groups or {}).values() for r in rr])
    candidates=defaultdict(list)
    for n in ix.nodes.values():
        k=n["kind"];p=n.get("path");label=n.get("label","")
        if k=="file":
            candidates[("modules",p)].append(n)
            candidates[("subsystems",n.get("group") or "—")].append(n)
        elif k=="route":candidates[("routes",route_key(n))].append(n)
        elif k=="table":candidates[("tables",label)].append(n)
        elif k=="env":candidates[("env",label)].append(n)
        elif k=="service":candidates[("services",label)].append(n)
        elif k=="ui" and p:candidates[("interface",p.rsplit("/",1)[-1]+"#"+label)].append(n)
    out={};membership={}
    for pair,count in counts.items():
        section,key=pair;ns=candidates.get(pair,[])
        paths=set();ids={n["id"] for n in ns}
        for n in ns:
            start=n["id"];path=ix.path_of(start)
            if path in files:paths.add(path)
            if section=="modules":
                ids.update(e["to"] for e in ix.out.get(start,[]) if e["rel"]=="defines")
            if section not in ("subsystems","modules"):
                for e in ix.out.get(start,[])+ix.inc.get(start,[]):
                    other=e["to"] if e["from"]==start else e["from"]
                    op=ix.path_of(other)
                    if op in files:paths.add(op)
        # Keep contributor scope even when identity is ambiguous. An
        # exclusively inactive ambiguity must not affect active coverage.
        membership[pair]=set(paths)
        if count!=1 or not ns or (len(ns)!=1 and section!="subsystems"):
            out[pair]=None;continue
        p=sorted(paths);identities=sorted(ids);hashes={v:files[v].get("content_sha256") for v in p}
        # Explicit row and graph identity; no fuzzy name or content-only matching.
        out[pair]={"paths":p,"nodes":identities,"identity":digest([section,key,p,identities]),
                   "hashes":hashes,"proven":bool(p) and all(isinstance(h,str) and HASH_RE.fullmatch(h) for h in hashes.values())}
    return (out,counts,membership) if with_membership else (out,counts)

def unproven(section,key):
    from .knowledge import allowed
    paths=[key] if section=="modules" and allowed(key) else []
    return {"paths":paths,"nodes":[],"identity":digest([section,key,"unproven"]),
            "hashes":{p:None for p in paths},"proven":False}

def same_identity(a,b):
    return bool(a and b and a["proven"] and b["proven"] and a["identity"]==b["identity"])

def exact_identity(a,b):
    return same_identity(a,b) and a["hashes"]==b["hashes"]

def make_id(section,key,anchor,text,ordinal,used):
    seed=[section,key,anchor["identity"],anchor["hashes"],ordinal,digest(text)]
    n=0
    while True:
        id="ann:"+digest([seed,n])
        if id not in used:return id
        n+=1

def check_history(r):
    a=r["anchor"];hist=r["known_hashes"]
    if not isinstance(hist,list) or len({digest(h) for h in hist})!=len(hist):
        raise ValueError("Invalid annotation proven history")
    for h in hist:
        if not isinstance(h,dict) or set(h)!=set(a["paths"]) or any(not isinstance(v,str) or not HASH_RE.fullmatch(v) for v in h.values()):
            raise ValueError("Invalid historical source digest set")
    if a["proven"] and a["hashes"] not in hist:
        raise ValueError("Current proven anchor missing from history")
    if not a["proven"] and hist:
        raise ValueError("Unverified anchor may not claim historical proof")

def historical_identity(r,current):
    return same_identity(r["anchor"],current) and current["hashes"] in r["known_hashes"]

def remember(r,current):
    if current["hashes"] not in r["known_hashes"]:
        r["known_hashes"].append(deepcopy(current["hashes"]))
        r["known_hashes"].sort(key=digest)
    r["anchor"]=deepcopy(current)

def distrust(r):
    """Keep note, prior asserted identity and hash as unverified, never rebind it by key."""
    r["anchor"]["proven"]=False
    r["known_hashes"]=[]
    r["provenance"]="unverified"
    if r["status"]!="retired":
        r["status"]="unresolved";r["reason"]="ledger_receipt_unverified"
def reconcile(records,old_graph,new_graph,cfg,existing,*,ledger_trusted=True):
    """Pure deterministic transition. The caller publishes ledger and graph atomically."""
    rows=manual_rows(existing)
    from .config import Config
    old_anchors,old_counts=anchors(old_graph or {},Config())
    new_anchors,new_counts=anchors(new_graph,cfg)
    prior=deepcopy(records);used={r["id"] for r in prior}
    if not ledger_trusted:
        for r in prior:distrust(r)
    prior_visible_ids={r["id"] for r in (old_graph or {}).get("row_annotations",[]) if r.get("status")=="bound"}
    bykey=defaultdict(list)
    for r in prior:bykey[(r["section"],r["key"])].append(r)
    occurrences=Counter((s,k) for s,k,_ in rows)
    # The previously visible generated row is the editing surface. No inference
    # that a missing row means a user asked to discard the stored annotation.
    for i,(section,key,text) in enumerate(rows):
        pair=(section,key)
        old_anchor=old_anchors.get(pair)
        scope_rows=[r for r in (old_graph or {}).get('row_annotations',[]) if
                    cfg.scope_paths is not None and (r['section'],r['key'])==pair and r.get('scope_source_proof')]
        if len(scope_rows)==1 and scope_rows[0]['text']==text:
            continue  # source excerpt is generated, not a second manual note
        protected={r['id'] for r in scope_rows}
        # A just-rendered row in a converging publication may already carry the
        # current record. Match exactly one previously bound lineage.
        bound=[r for r in bykey[pair] if r['id'] not in protected and r["status"]=="bound" and
               (same_identity(r["anchor"],old_anchor) or (old_graph is not None and same_identity(r["anchor"],new_anchors.get(pair))))]
        if not bound and occurrences[pair]==1:
            bound=[r for r in bykey[pair] if r['id'] not in protected and r["status"]=="bound" and r["text"]==text]
        if occurrences[pair]==1 and len(bound)==1:
            if text is None:
                # A scope-hidden row displays a draft, not a user deletion.
                if bound[0]["id"] in prior_visible_ids:
                    bound[0]["status"]="retired";bound[0]["reason"]="annotation_explicitly_cleared"
            elif old_graph is not None:bound[0]["text"]=text
            continue
        if text is None:continue
        anchor=old_anchor
        # Without a sealed previous graph, a new same-key row proves nothing about old prose.
        anchor=deepcopy(anchor or unproven(section,key))
        # Never assign ambiguous duplicate row text to a candidate. Keep every
        # occurrence, even if its text equals another occurrence.
        ambiguous=occurrences[pair]!=1 or old_counts.get(pair,0)>1
        status="bound" if anchor["proven"] and not ambiguous else "unresolved"
        reason="same_proven_anchor" if status=="bound" else ("ambiguous_row_key" if ambiguous else "identity_unproven")
        # A previously bound row can be present in input after an interrupted
        # publish. If no other candidate exists, do not create a second record.
        match=[r for r in bykey[pair] if r["status"]!="retired" and r["text"]==text and
               exact_identity(r["anchor"],anchor)]
        if not ambiguous and len(match)==1:continue
        if not ambiguous and old_graph is None and len([r for r in bykey[pair] if r["status"]=="unresolved" and r["text"]==text and not r["anchor"]["proven"]])==1:continue
        id=make_id(section,key,anchor,text,i,used);used.add(id)
        item=dict(id=id,section=section,key=key,text=text,anchor=anchor,status=status,reason=reason,
                  known_hashes=[deepcopy(anchor["hashes"])] if anchor["proven"] else [],
                  provenance="current_surface" if status=="bound" else "unverified",adoption_proof=None)
        prior.append(item);bykey[pair].append(item)
    # Resolve exact rollback only on unique current identity and previous proof.
    for pair,group in bykey.items():
        cur=new_anchors.get(pair)
        eligible=[]
        for r in group:
            if r["status"]=="retired":continue
            if r["reason"]=="ambiguous_row_key" and not r["anchor"]["proven"]:continue
            if r["status"]=="bound":
                if (old_graph is not None and same_identity(r["anchor"],cur)) or historical_identity(r,cur):eligible.append(r)
                else:
                    r["status"]="unresolved"
                    r["reason"]="ambiguous_row_key" if new_counts.get(pair,0)>1 else (
                               "identity_changed" if pair in new_counts else "row_removed_or_moved")
            elif historical_identity(r,cur):eligible.append(r)
        if len(eligible)==1:
            r=eligible[0];r["status"]="bound";r["reason"]="same_proven_anchor"
            remember(r,cur)
        elif len(eligible)>1:
            for r in eligible:r["status"]="unresolved";r["reason"]="multiple_annotation_claims"
    return sorted(prior,key=lambda r:r["id"])

def visible(records,graph,cfg,root,active_pins=None):
    """Never expose records tied to private/ignored/revoked paths. Ledger stays private."""
    from .knowledge import allowed
    files={n["path"] for n in graph.get("nodes",[]) if n.get("kind")=="file"}
    result=[]
    for r in records:
        if r["status"]=="retired":continue
        if r["section"]=="modules" and (not allowed(r["key"]) or cfg.is_ignored(r["key"])):continue
        paths=r["anchor"]["paths"]
        if not r["anchor"]["proven"] and not paths and (active_pins is not None or cfg.ignore):continue
        if active_pins is not None and (not paths or not set(paths)<=set(active_pins)):continue
        hidden=False
        for path in paths:
            if not allowed(path) or cfg.is_ignored(path):
                hidden=True;break
            # Existing but no longer indexed means scope narrowed, not that
            # an old annotation may be disclosed as an unresolved citation.
            try:
                from .freshness import local
                if path not in files and local(root,path).exists():
                    hidden=True;break
            except (OSError,ValueError):
                hidden=True;break
        if hidden:continue
        # A legacy unproven, non-path key is safe only while not operating in
        # a narrowed profile; never claim it has a confirmed target.
        item={**r,"anchor":deepcopy(r["anchor"])}
        # Original adoption scope proof is private ledger provenance, not a
        # public record field (the public record keeps its provenance label).
        item.pop("adoption_proof",None)
        result.append(item)
    return sorted(result,key=lambda r:r["id"])

def adoption_manifest(graph,cfg,root,existing,map_sha):
    """Explicit, pinned current-source adoption of a virgin legacy Markdown.
    
    No name-only match or previous historical claim is accepted. The declaration
    binds exact authored map bytes, current graph scope, unique rows and source
    hashes. It is local provenance, not independent truth about prose.
    """
    from .knowledge import allowed
    from .scaffold import is_unfinished
    if not isinstance(map_sha,str) or not HASH_RE.fullmatch(map_sha):
        raise ValueError("Legacy annotation adoption: invalid map digest")
    files={n["path"]:n.get("content_sha256") for n in graph["nodes"] if n.get("kind")=="file"}
    if any(not isinstance(h,str) or not HASH_RE.fullmatch(h) for h in files.values()):
        raise ValueError("Legacy annotation adoption: invalid source proof")
    current,counts=anchors(graph,cfg)
    rows=manual_rows(existing)
    occurrences=Counter((s,k) for s,k,_ in rows)
    declared=[]
    for section,key,text in rows:
        if text is None or is_unfinished(text):continue
        pair=(section,key)
        anchor=current.get(pair)
        if (occurrences[pair]!=1 or counts.get(pair)!=1 or not anchor or not anchor["proven"]
                or not anchor["paths"] or any(not allowed(p) or cfg.is_ignored(p) or files.get(p)!=h
                    for p,h in anchor["hashes"].items())):
            raise ValueError("Legacy annotation adoption: row identity or scope is not proved")
        declared.append(dict(section=section,key=key,text_sha256=digest(text),anchor=deepcopy(anchor)))
    if not declared:
        raise ValueError("Legacy annotation adoption: no authored rows")
    from .freshness import metadata,MODEL,local
    from .release import read_model
    # Metadata is authoritative even when config intentionally excludes its
    # file from graph nodes. Ignore only the declaration's own hash.
    meta={k:v for k,v in metadata(root).items() if k!=ADOPTION}
    graph_meta={k:v for k,v in graph["source"].get("metadata",{}).items() if k!=ADOPTION}
    if meta!=graph_meta:
        raise ValueError("Legacy annotation adoption: metadata changed")
    profile=None
    if local(root,MODEL).is_file():
        model=read_model(root,graph)
        active=model["active"];selected=model["profiles"][active]
        profile=dict(name=active,version=selected["version"],pins=sorted(selected["pins"].items()))
    payload=dict(schema=2,map_sha256=map_sha,
                 scope_sha256=digest([sorted(files.items()),meta,profile]),
                 rows=sorted(declared,key=lambda r:(r["section"],r["key"])))
    return {**payload,"checksum":digest(payload)}


def adopt_legacy(path,graph,cfg,root,existing,map_sha):
    """Validate an explicit declaration; return identity records, no writes."""
    try:
        if path.stat().st_size>MAX_BYTES:
            raise ValueError("oversized")
        raw=path.read_bytes()
        actual=json.loads(raw.decode("utf8"))
        expected=adoption_manifest(graph,cfg,root,existing,map_sha)
        if actual!=expected:
            raise ValueError("mismatch")
    except (ValueError,TypeError,KeyError,OSError) as exc:
        # A forged declaration can contain private paths/text. Never echo it.
        raise ValueError("Legacy annotation adoption does not match the current map, source or scope") from None
    anchored={(r["section"],r["key"]):r["anchor"] for r in expected["rows"]}
    proof=dict(schema=2,checksum=expected["checksum"],map_sha256=expected["map_sha256"],
               scope_sha256=expected["scope_sha256"],manifest_sha256=hashlib.sha256(raw).hexdigest())
    ids=set();records=[]
    for ordinal,(section,key,text) in enumerate(manual_rows(existing)):
        if text is None:continue
        anchor=anchored[(section,key)]
        id=make_id(section,key,anchor,text,ordinal,ids);ids.add(id)
        records.append(dict(id=id,section=section,key=key,text=text,anchor=deepcopy(anchor),
                            status="bound",reason="same_proven_anchor",
                            known_hashes=[deepcopy(anchor["hashes"])],provenance="pinned_legacy_adoption",
                            adoption_proof=deepcopy(proof)))
    return sorted(records,key=lambda r:r["id"])


def prepare_legacy_adoption(root):
    """Explicit local operation producing a proposal manifest, not a graph."""
    from .config import load_config
    from .freshness import local,sha,atomic_text,RECEIPT,PRIMARY_PENDING,HTML,ATLAS
    from .primary_update import STATE,LOCK
    from .following import exclusive
    from .continuity import inputs,baseline
    from .build import build_graph,graph_stats
    from .metrics import enrich,MetricsOptions
    from .schema import validate_graph
    from .knowledge_tools import revision
    root=root.resolve(strict=True);cfg=load_config(root)
    with exclusive(root,lock_path=LOCK):
        for rel in (cfg.graph,LEDGER,RECEIPT,PRIMARY_PENDING,STATE,HTML,ATLAS,ADOPTION):
            if local(root,rel).exists():
                raise ValueError("Legacy adoption preparation requires a virgin map and no prior declaration")
        md=local(root,(cfg.map_files or ["docs/PROJECT-MAP.md"])[0])
        before=inputs(root,cfg);head=revision(root);map_sha=sha(md)
        graph=build_graph(root,cfg,history_limit=500)
        enrich(graph,MetricsOptions(**cfg.metrics));graph["stats"]=graph_stats(graph)
        if any(p.severity=="error" for p in validate_graph(graph)) or baseline(graph)!=before:
            raise ValueError("Legacy adoption preparation: invalid source graph")
        manifest=adoption_manifest(graph,cfg,root,md.read_text("utf8"),map_sha)
        if before!=inputs(root,cfg) or head!=revision(root) or sha(md)!=map_sha:
            raise ValueError("Legacy adoption preparation: inputs changed")
        target=local(root,ADOPTION)
        atomic_text(target,json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2)+"\n")
        return dict(ok=True,rows=len(manifest["rows"]),checksum=manifest["checksum"],
                    provenance="pinned_legacy_adoption",published=False)


def public_coverage(graph,cfg,pins):
    """Count only rows provably in the active profile using public annotations."""
    from .scaffold import build_sections,is_unfinished
    current,counts,membership=anchors(graph,cfg,with_membership=True)
    permitted=set(pins)
    # Scope-first fallback for an anchor with no attributable contributor.
    # Same path-based projection as release.scoped_graph; no private rows.
    active_nodes=[n for n in graph["nodes"] if n.get("path") in permitted]
    active_ids={n["id"] for n in active_nodes}
    active_graph={**graph,"nodes":active_nodes,
                  "edges":[e for e in graph["edges"] if e["from"] in active_ids and e["to"] in active_ids]}
    active_pairs={(s.id,k) for s in build_sections(active_graph,cfg)
                  for k,_,_ in s.rows+[r for group in (s.groups or {}).values() for r in group]}
    bound=defaultdict(list)
    for r in graph.get("row_annotations",[]):
        if r.get("status")=="bound" and r["anchor"]["proven"] and set(r["anchor"]["paths"])<=permitted:
            bound[(r["section"],r["key"])].append(r["text"])
    rows=unfinished=0
    scope_unresolved=False
    for s in build_sections(graph,cfg):
        for key,_,draft in s.rows+[row for group in (s.groups or {}).values() for row in group]:
            pair=(s.id,key);anchor=current.get(pair)
            contributors=membership.get(pair,set())
            if contributors:
                if not contributors.intersection(permitted):
                    continue
            elif pair not in active_pairs:
                continue
            if not anchor or not anchor["proven"] or counts.get(pair)!=1:
                scope_unresolved=True
                continue
            if not set(anchor["paths"])<=permitted:
                continue
            rows+=1
            descriptions=bound[pair]
            unfinished+=int(len(descriptions)!=1 or is_unfinished(descriptions[0]))
    return dict(rows=rows,unfinished=unfinished,scope_unresolved=scope_unresolved)


def authored_projection(records,graph,cfg,root,existing,visible_paths,active_pins=None):
    """Project editable prose to identity/text/retirement, never generated binding state.

    The caller has verified the ledger and graph receipt. Reconciliation is pure,
    so unsaved-to-ledger edits on the current Markdown surface are included.
    """
    projected=reconcile(records,graph,graph,cfg,existing,ledger_trusted=True)
    scope_graph={'nodes':[{'kind':'file','path':p} for p in visible_paths]}
    # visible() intentionally omits retired records from public rendering. The
    # fingerprint must count explicit retirement too, without exporting it.
    visibility_rows=[dict(r,status='unresolved') if r['status']=='retired' else r for r in projected]
    permitted={r['id'] for r in visible(visibility_rows,scope_graph,cfg,root,active_pins)}
    return sorted((r['id'],digest(r['text']),r['status']=='retired')
                  for r in projected if r['id'] in permitted)


def active_profile_pins(root,graph):
    from .freshness import MODEL,local
    if not local(root,MODEL).is_file():return None
    from .release import read_model
    model=read_model(root,graph)
    return model["profiles"][model["active"]]["pins"]

