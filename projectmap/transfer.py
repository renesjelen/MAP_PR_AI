"""Read-only readiness projection. No inference of approval from authored text."""
from . import worklog
from .release import require, valid_sha
from .knowledge import allowed


def collect(root, task, args):
    """Only on explicit save. Omission retains prior same-task references."""
    from .handoff_bundle import note_refs, NOTE_KINDS, ERROR
    from .freshness import local
    from .config import load_config_public
    from .context import tracked_files
    import hashlib
    import re
    if 'note_refs' in args:
        return note_refs(root,args['note_refs'])
    old = worklog.latest(root,task,'handoff')
    worklog.require_visible_history(root,[old])
    prior = old['data'].get('note_refs',[]) if old else []
    require(isinstance(prior,list) and len(prior)<=64,ERROR)
    paths=set(tracked_files(root,config=load_config_public(root)))
    found=[]
    for path in sorted(set(args.get('paths',[]))):
        if not (allowed(path) and path in paths and path.lower().endswith('.md')):
            continue
        p=local(root,path)
        if p.stat().st_size>2_000_000:
            continue
        raw=p.read_bytes()
        try:
            lines=raw.decode('utf-8-sig').splitlines()
        except UnicodeError:
            continue
        stamp=hashlib.sha256(raw).hexdigest()
        for line,text in enumerate(lines,1):
            marker=re.match(r'^\[map:([A-Za-z0-9_-]+):([a-z_]+)\]\s+\S',text)
            if marker and marker[1]==task and marker[2] in NOTE_KINDS:
                found.append(dict(kind=marker[2],path=path,line=line,sha256=stamp))
                require(len(found)<=64,ERROR)
    if found:
        found=note_refs(root,found)
    merged={worklog.digest(row):row for row in prior+found}
    require(len(merged)<=64,ERROR)
    return list(merged.values())


def references(entry, files, cfg):
    """Project typed pointers only. Never read arbitrary paths from the journal."""
    if not entry:
        return []
    from .handoff_bundle import NOTE_KINDS, ERROR
    rows = entry['data'].get('note_refs', [])
    require(isinstance(rows, list) and len(rows) <= 64, ERROR)
    result = []
    for r in rows:
        require(isinstance(r, dict) and set(r) == {'kind','path','line','sha256'}
                and r['kind'] in NOTE_KINDS and allowed(r['path'])
                and type(r['line']) is int and r['line'] > 0 and valid_sha(r['sha256']), ERROR)
        if cfg.is_ignored(r['path']) or r['path'] not in files:
            # A reference may outlive its path. Never expose a newly private name.
            result.append(dict(kind=r['kind'], currentness='HISTORIC',
                               reason='outside_current_inputs', reference_id=worklog.digest(r)))
            continue
        current = files[r['path']] == r['sha256']
        result.append(dict(r, origin='authored_reference', record_digest=worklog.digest(entry),
                           currentness='CURRENT_REFERENCE' if current else 'HISTORIC',
                           reason=None if current else 'source_deleted_or_changed'))
    return result


def resume_index(rows, files, cfg):
    refs = references(rows.get('handoff'), files, cfg)
    current = {r['kind'] for r in refs if r['currentness']=='CURRENT_REFERENCE'}
    return dict(records={k:worklog.digest(v) for k,v in rows.items() if v},
                references=refs, missing_references=sorted({'goal','last_result','next_effect'}-current),
                historic=sum(r['currentness']=='HISTORIC' for r in refs),
                advisory=True, authorizes_completion=False)


def assess(payload):
    """Package, source currency, evidence and completion are distinct."""
    ids = payload['record_ids']
    checks = payload['checks']
    missing = ['missing_'+part for part in ('plan','review','handoff') if not valid_sha(ids.get(part))]
    decision_refs=payload.get('decision_references',[])
    if not payload['basis']['scope_limited'] and (
            ids.get('handoff')!=payload.get('authored_reference_record')):
        missing.append('handoff_record_mismatch')
    if not payload['basis']['map_verified']:
        missing.append('unverified_snapshot')
    cutoff=payload.get('checkpoint_cutoff')
    if not payload['basis']['scope_limited'] and cutoff is not None and cutoff.get('status')!='CURRENT':
        missing.append('checkpoint_cutoff_not_current')
    current = {'CURRENT_DECLARATION','CURRENT_REFERENCE'}
    if not any(r.get('currentness') in current for r in payload['goals']):
        missing.append('missing_current_goal')
    if not payload['basis']['scope_limited']:
        if not any(r.get('currentness') in current for r in payload['constraints']):
            missing.append('missing_current_constraint')
        for field in ('last_result','next_effect_refs'):
            if not any(r.get('currentness') in current for r in payload[field]):
                missing.append('missing_current_'+field)
    if not payload['basis']['scope_limited'] and any(
            r.get('currentness')=='HISTORIC' for group in ('last_result','next_effect_refs')
            for r in payload[group]):
        missing.append('reconcile_handoff_references')
    if not checks:
        missing.append('missing_check_contract')
    seen=set()
    for item in checks:
        if item['id'] in seen:
            missing.append('duplicate_check:'+item['id'])
        seen.add(item['id'])
        if item['status']!='PASS':
            missing.append('unresolved_check:'+item['id'])
        if item['status']=='PASS' and not payload['basis']['scope_limited']:
            proof=item.get('proof')
            if not (isinstance(proof,dict) and proof.get('bound') is True
                    and proof.get('review_digest')==ids.get('review')
                    and valid_sha(proof.get('artifact_sha256'))):
                missing.append('unbound_log:'+item['id'])
            if item.get('kind')=='auto' and not (isinstance(proof,dict) and proof.get('runner_recorded') is True):
                missing.append('missing_local_execution:'+item['id'])
        if item['status']=='PASS' and not item.get('proof'):
            missing.append('missing_proof:'+item['id'])
    if any(v.get('currentness')=='HISTORIC' for v in decision_refs):
        missing.append('reconcile_decision_reference')
    if not (payload['decisions'] or any(r['kind']=='decision' and r.get('currentness') in current
                                        for r in decision_refs)):
        missing.append('no_decision_basis')
    for field in ('goals','constraints','decisions'):
        if any(v.get('currentness') in ('HISTORIC','UNVERIFIED') for v in payload[field]):
            missing.append('reconcile_'+field)
    failures = list(dict.fromkeys(missing + payload['blockers']))
    return dict(status='INCOMPLETE' if missing else 'RECORDED',
                missing=missing, recorded_checks=len(checks),
                strict_ready=not failures, strict_blockers=failures,
                independent_acceptance=False, execution_verified=False,
                local_runner_checks=sum(isinstance(r.get('proof'),dict) and r['proof'].get('runner_recorded') is True for r in checks),
                next_tool='task_resume', task=payload['task'])
