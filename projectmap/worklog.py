"""Local task records. Only an explicit CLI --save appends an entry."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from uuid import uuid4

from .config import load_config
from .context import tracked_files
from .freshness import MODEL, local, metadata, sha, verify
from .release import read_json, require, valid_sha, words

STORE = '.projectmap/private-sessions/workflow'
KINDS = {'task_prepare':'plan', 'change_review':'review', 'agent_handoff':'handoff', 'record_lesson':'proposal'}


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}', value)
            and not PureWindowsPath(value).is_reserved(), 'Нужен безопасный ID задачи')
    return value


def folder(root, task):
    return local(root, STORE+'/'+identifier(task))


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf8')).hexdigest()


def snapshot_paths(root,cfg):
    """Use exactly the source-inventory exclusions of the lifecycle snapshot."""
    skip={MODEL,(cfg.map_files or ['docs/PROJECT-MAP.md'])[0]}
    return [p for p in tracked_files(root,config=cfg) if p not in skip]


def input_identity(root):
    """Endpoint identity of visible tracked inputs, not an edit journal.

    Ignore atime (reads may change it), private/generated excluded inputs and
    the two lifecycle exceptions. Detect common edit/restore or replace/restore
    via mtime, ctime and inode metadata where the filesystem supports them.
    """
    import os
    import stat
    from .scope import _public_stamp
    try:
        before=_public_stamp(root)
        require(before[1] is None,'Input identity requires unscoped authority')
        paths=snapshot_paths(root,load_config(root))
        require(_public_stamp(root)==before,'Input identity authority changed')
        result={}
        for p in paths:
            st=os.stat(local(root,p),follow_symlinks=False)
            require(stat.S_ISREG(st.st_mode),'Tracked input identity unavailable')
            result[p]=(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns,st.st_mode)
        require(_public_stamp(root)==before,'Input identity authority changed')
        return digest(result)
    except (OSError,ValueError,TypeError,KeyError):
        # Do not expose a path that may no longer be within public authority.
        raise ValueError('Tracked input identity unavailable or authority changed') from None


def snapshot(root):
    """Cover configured inputs, allowing regeneration of the map and roll-forward of pin hashes."""
    cfg = load_config(root)
    state = {p:sha(local(root,p)) for p in snapshot_paths(root,cfg)}
    meta = metadata(root)
    if meta[MODEL]:
        release = read_json(local(root,MODEL))
        for profile in release['profiles'].values():
            profile['pins'] = sorted(profile['pins'])
        meta[MODEL] = digest(release)
    return digest([state,meta])


def read_entry(root, path):
    checked = local(root, path.relative_to(root).as_posix())
    require(checked.is_file() and checked.stat().st_size <= 4_000_000, 'Повреждена запись задачи')
    data = read_json(checked)
    require(isinstance(data,dict), 'Неверный формат записи')
    checksum = data.pop('checksum',None)
    require(checksum == digest(data) and data.get('task') == path.parent.name
            and data.get('kind') == path.stem.split('_')[-1], 'Нарушена целостность записи задачи')
    return data


def latest(root, task, kind):
    home = folder(root,task)
    paths = sorted(home.glob('*_'+kind+'.json')) if home.is_dir() else []
    return read_entry(root,paths[-1]) if paths else None


def last_handoff(root, task=None):
    if task:
        return latest(root,task,'handoff')
    base = local(root,STORE)
    if not base.is_dir():
        return None
    names = [p for d in base.iterdir() if d.is_dir() and d.resolve()==d
             for p in d.glob('*_handoff.json')]
    return read_entry(root,max(names,key=lambda p:p.name)) if names else None


def task_lock(root, task):
    """One cooperating writer lock for the unscoped task journal and index."""
    from .following import exclusive
    return exclusive(root,lock_path=folder(root,task).relative_to(root).as_posix()+'/register.lock')


def append(root, task, tool, value):
    with task_lock(root,task):
        return _append_locked(root,task,tool,value)


def _append_locked(root, task, tool, value):
    require(tool in KINDS,'Эта команда не сохраняет записи')
    home = folder(root,task)
    now = datetime.now(timezone.utc)
    kind = KINDS[tool]
    if kind=='plan':
        require(latest(root,task,'plan') is None,'New task plan requires new ID')
    if kind=='review':
        current_plan=latest(root,task,'plan')
        require(current_plan and value.get('plan_digest')==digest(current_plan),'Review plan changed')
    record = dict(schema=1,task=task,kind=kind,at=now.isoformat(),data=value)
    from .freshness import atomic_text
    if kind=='proposal':
        # Bind only an explicitly visible authored source. Legacy proposals
        # without this pin remain unverified; this is not owner approval.
        from .knowledge import allowed
        source=value.get('source')
        if allowed(source) and source in tracked_files(root,config=load_config(root)):
            record['data']=dict(value,source_sha256=sha(local(root,source)))
    if kind in ('plan','review','handoff'):
        from .continuity import checkpoint
        record['inputs']=checkpoint(root,task)
        if 'snapshot' in value:
            require(value['snapshot']==snapshot(root) and value['graph_sha256']==sha(local(root,load_config(root).graph)),
                    'Изменилось основание записи. Повторите анализ.')
    if kind=='handoff' and latest(root,task,'plan') is not None:
        from .checkpoint_cutoff import seal
        record['data']=dict(value,cutoff=seal(root,task,value,record['inputs']))
    text = json.dumps(dict(record,checksum=digest(record)),ensure_ascii=False,indent=2)+'\n'
    require(len(text.encode('utf8'))<4_000_000, 'Слишком большая запись')
    filename = now.strftime('%Y%m%dT%H%M%S%f')+'_'+uuid4().hex[:8]+'_'+kind+'.json'
    home.mkdir(parents=True,exist_ok=True)
    file = local(root,home.relative_to(root).as_posix()+'/'+filename)
    atomic_text(file,text)
    return file.relative_to(root).as_posix()


def obligations(report):
    result = {}
    for key, rule in report['rules'].items():
        if rule['level']=='required':
            for check in rule['checks']:
                result['rule/'+check] = report['checks'][check]['kind']
    reg = report['regression']
    for key, item in reg['checks'].items():
        if item['required']:
            result['case/'+key] = 'manual' if item['entrypoint']=='manual' else 'auto'
    named = {v['test'] for v in reg['checks'].values() if v['required']}
    for path, item in reg['tests'].items():
        if item['required'] and path not in named:
            result['file/'+path] = 'auto'
    return result


SCOPE_REVIEW_ACTION = (
    'Review all outside-plan pages before update or tests. Revert unwanted edits, or explicitly '
    'record all retained paths with reasons in change_review --args JSON scope_decisions '
    '(path: "include: reason") --save, using the current snapshot. A saved review alone is not consent.'
)


def scope_decisions_valid(outside, decisions):
    # A saved review alone does not approve files outside the immutable task plan.
    if not outside:
        return decisions is None or decisions == {}
    return (isinstance(decisions,dict) and set(decisions)==set(outside)
            and all(isinstance(v,str) and v.startswith('include:') and v[8:].strip()
                    and len(v)<=1000 and not any(ord(c)<32 for c in v)
                    for v in decisions.values()))


HISTORICAL_SCOPE_ERROR = 'Historical task scope is no longer visible. Reconcile access scope before resuming.'


def require_visible_history(root, entries, *, cfg=None, visible=None):
    # Check only records this operation will expose; never include excluded paths in errors.
    entries=[entry for entry in entries if entry]
    if not entries:
        return
    try:
        from .continuity import previous
        cfg=cfg if cfg is not None else load_config(root)
        visible=set(tracked_files(root,config=cfg) if visible is None else visible)
        for entry in entries:
            data=entry['data']
            old=previous(root,entry)
            paths=set((old or {}).get('files',{}))
            for field in ('requested','paths','outside_plan','impacted_files'):
                paths.update(data.get(field,[]))
            if entry['kind']=='proposal':
                paths.add(data['source'])
            # Also cover legacy records lacking a source checkpoint.
            paths.update(k[5:] for k in data.get('required',{}) if k.startswith('file/'))
            paths.update(data.get('regression',{}).get('tests',{}))
            for path in paths:
                if cfg.is_ignored(path):
                    raise ValueError(HISTORICAL_SCOPE_ERROR)
                if path in visible:
                    continue
                target=local(root,path)
                # A scope may name a directory rather than an individual file.
                if target.is_dir() and any(p.startswith(path.rstrip('/')+'/') for p in visible):
                    continue
                if target.exists():
                    raise ValueError(HISTORICAL_SCOPE_ERROR)
    except (ValueError,TypeError,KeyError,OSError) as exc:
        # local() and parsing errors can embed a historical path. Do not propagate them.
        raise ValueError(HISTORICAL_SCOPE_ERROR) from None


def proposals(root, task, *, visible_only=False):
    home=folder(root,task)
    entries=[read_entry(root,p) for p in sorted(home.glob('*_proposal.json'))]
    if not visible_only:
        require_visible_history(root,entries)
        return entries
    # Agent overview is only a count, not a request for hidden proposal bodies.
    cfg=load_config(root)
    visible=tracked_files(root,config=cfg)
    result=[]
    for entry in entries:
        try:
            require_visible_history(root,[entry],cfg=cfg,visible=visible)
        except ValueError:
            continue
        result.append(entry)
    return result


def valid_artifact(root,task,receipt):
    name=receipt.get('artifact')
    if not (isinstance(name,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,120}\.(?:log|txt)',name)
            and not PureWindowsPath(name).is_reserved() and valid_sha(receipt.get('artifact_sha256'))):
        return False
    path=local(root,folder(root,task).relative_to(root).as_posix()+'/'+name)
    if not path.is_file() or not 0<path.stat().st_size<=16_384:
        return False
    raw=path.read_bytes()
    try:
        actual=raw.decode('utf-8-sig').strip()
    except UnicodeError:
        return False
    return (hashlib.sha256(raw).hexdigest()==receipt['artifact_sha256']
            and bool(actual) and actual==receipt.get('observed'))


def completion(root, task):
    home = folder(root,task)
    plan = latest(root,task,'plan')
    review = latest(root,task,'review')
    require_visible_history(root,[plan,review])
    blockers, statuses = [], {}
    state = verify(root)
    if not state['ok']:
        blockers.append('map_not_verified')
    if not plan:
        blockers.append('missing_plan')
    if not review:
        blockers.append('missing_review')
    if review and plan and review['data']['plan_digest'] != digest(plan):
        blockers.append('different_plan')
    target = snapshot(root)
    if review:
        # Ordinary regeneration leaves the authored map unchanged. Hand edits do not.
        from .continuity import previous,authored_map,inputs
        checkpoint=previous(root,review)
        map_changed=False
        if checkpoint and checkpoint.get('authored_map'):
            cfg=load_config(root)
            map_changed=checkpoint['authored_map']!=authored_map(root,cfg,inputs(root,cfg))
        if not scope_decisions_valid(review['data'].get('outside_plan',[]),
                                     review['data'].get('scope_decisions')):
            blockers.append('scope_review_required')
        if review['data']['snapshot'] != target or map_changed:
            blockers.append('different_sources')
    required = {}
    for entry in (plan,review):
        if entry:
            required.update(entry['data']['required'])
    if not required:
        blockers.append('no_required_checks_declared')
    record = local(root,home.relative_to(root).as_posix()+'/evidence.json')
    proof = {}
    evidence_bytes = None
    if record.is_file():
        require(record.stat().st_size<4_000_000,'Слишком большой отчёт')
        evidence_bytes=record.read_bytes()
        require(len(evidence_bytes)<4_000_000,'Слишком большой отчёт')
        from .release import strict_object
        def invalid(_):
            raise ValueError('Invalid evidence number')
        value=json.loads(evidence_bytes.decode('utf-8-sig'),object_pairs_hook=strict_object,parse_constant=invalid)
        require(isinstance(value,dict) and isinstance(value.get('checks'),dict),'Неверный отчёт')
        if (value.get('schema')!=1 or value.get('task')!=task or value.get('snapshot')!=target
            or not review or 'different_sources' in blockers or 'different_plan' in blockers
            or value.get('review_digest')!=digest(review)):
            blockers.append('evidence_mismatch')
        else:
            proof=value['checks']
    else:
        blockers.append('missing_evidence')
    log_receipts = {}
    for key, kind in sorted(required.items()):
        row=proof.get(key,{})
        require(isinstance(row,dict),'Неверная запись проверки')
        status=row.get('status','NOT RUN')
        require(status in ('PASS','FAIL','BLOCKED','NOT RUN'),'Неизвестный статус проверки')
        if status=='PASS':
            name=row.get('log')
            valid=(words(name) and re.fullmatch(r'[A-Za-z0-9_-]{1,120}\.(?:log|txt|json)',name)
                   and name!='evidence.json' and not PureWindowsPath(name).is_reserved() and valid_sha(row.get('sha256'))
                   and row.get('kind')==kind and (kind!='manual' or words(row.get('observer'))))
            if valid:
                path=local(root,home.relative_to(root).as_posix()+'/'+name)
                valid=path.is_file() and path.stat().st_size>0 and sha(path)==row['sha256'].lower()
            if not valid:
                status='INVALID EVIDENCE'
            else:
                # Legacy free-form logs remain available but cannot pass a strict transfer.
                bound=False
                runner=False
                if name.endswith('.json') and path.stat().st_size<=2_000_000:
                    try:
                        raw=path.read_bytes()
                        from .structured_report import _parse
                        receipt=_parse(raw.decode('utf-8-sig'))
                        bound=(hashlib.sha256(raw).hexdigest()==row['sha256'].lower()
                               and isinstance(receipt,dict)
                               and receipt.get('schema')=='projectmap.check.v1'
                               and receipt.get('task')==task and receipt.get('check')==key
                               and receipt.get('kind')==kind and receipt.get('status')=='PASS'
                               and valid_artifact(root,task,receipt)
                               and receipt.get('review_digest')==digest(review)
                               and receipt.get('snapshot')==target
                               and type(receipt.get('exit')) is int and receipt['exit']==0
                               and words(receipt.get('command')) and words(receipt.get('observed'))
                               and words(receipt.get('expected')) and receipt['observed']==receipt['expected'])
                        if bound and 'execution' in receipt:
                            from .check_runner import valid_execution, pins
                            runner=valid_execution(root,task,receipt,plan)
                            if runner:
                                spec=plan['data']['check_commands'][key]
                                runner=pins(root,spec)==receipt['execution']['dependencies']
                            bound=bound and runner
                    except (ValueError,TypeError,UnicodeError,RecursionError):
                        bound=False
                if kind=='auto' and plan and key in plan['data'].get('check_commands',{}) and not runner:
                    status='INVALID EVIDENCE'
                if name.startswith('bound-') and not bound:
                    status='INVALID EVIDENCE'
                log_receipts[key]=dict(artifact_sha256=receipt["artifact_sha256"] if bound else None,log=name,sha256=row['sha256'].lower(),bound=bound,
                                       review_digest=digest(review),snapshot=target,
                                       observation_matches_artifact=bound,runner_recorded=runner and bound,execution_verified=False)
        statuses[key]=status
        if status!='PASS':
            blockers.append(key)
    # Detect cooperating journal/index generations as well as end-state source
    # hashes. This is not a continuous filesystem monitor and cannot prove ABA.
    if (snapshot(root)!=target or latest(root,task,'plan')!=plan
            or latest(root,task,'review')!=review
            or (record.is_file() and record.stat().st_size>=4_000_000)
            or (record.read_bytes() if record.is_file() else None)!=evidence_bytes):
        blockers.append('concurrent_change')
        for key in statuses:
            if statuses[key]=='PASS':
                statuses[key]='NOT RUN'
                log_receipts.pop(key,None)
                if key not in blockers:
                    blockers.append(key)
    require_visible_history(root,[plan,review])
    return dict(task=task, snapshot=target, review_digest=digest(review) if review else None,
                map_verified=state['ok'],required=required,statuses=statuses,blockers=blockers,log_receipts=log_receipts,
                evidence_recorded=not blockers,evidence_file=record.relative_to(root).as_posix(),
                result='incomplete' if blockers else 'ready_for_human_review',
                note='Проверены заявленные статусы и хеши журналов. Содержание и фактический запуск подтверждает проверяющий.')
