"""Local task records. Only an explicit CLI --save appends an entry."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .config import load_config
from .context import tracked_files
from .freshness import MODEL, local, metadata, sha, verify
from .release import read_json, require, valid_sha, words

STORE = '.projectmap/private-sessions/workflow'
KINDS = {'task_prepare':'plan', 'change_review':'review', 'agent_handoff':'handoff', 'record_lesson':'proposal'}


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}', value)
            and not Path(value).is_reserved(), 'Нужен безопасный ID задачи')
    return value


def folder(root, task):
    return local(root, STORE+'/'+identifier(task))


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode('utf8')).hexdigest()


def snapshot(root):
    """Cover configured inputs, allowing regeneration of the map and roll-forward of pin hashes."""
    cfg = load_config(root)
    skip = {MODEL, (cfg.map_files or ['docs/PROJECT-MAP.md'])[0]}
    state = {p:sha(local(root,p)) for p in tracked_files(root,config=cfg) if p not in skip}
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


def append(root, task, tool, value):
    require(tool in KINDS,'Эта команда не сохраняет записи')
    home = folder(root,task)
    now = datetime.now(timezone.utc)
    kind = KINDS[tool]
    record = dict(schema=1,task=task,kind=kind,at=now.isoformat(),data=value)
    from .freshness import atomic_text
    if kind in ('plan','review','handoff'):
        from .continuity import checkpoint
        record['inputs']=checkpoint(root,task)
        if 'snapshot' in value:
            require(value['snapshot']==snapshot(root) and value['graph_sha256']==sha(local(root,load_config(root).graph)),
                    'Изменилось основание записи. Повторите анализ.')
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


def completion(root, task):
    home = folder(root,task)
    plan = latest(root,task,'plan')
    review = latest(root,task,'review')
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
    if record.is_file():
        require(record.stat().st_size<4_000_000,'Слишком большой отчёт')
        value = read_json(record)
        require(isinstance(value,dict) and isinstance(value.get('checks'),dict),'Неверный отчёт')
        if (value.get('schema')!=1 or value.get('task')!=task or value.get('snapshot')!=target
            or not review or 'different_sources' in blockers or 'different_plan' in blockers
            or value.get('review_digest')!=digest(review)):
            blockers.append('evidence_mismatch')
        else:
            proof=value['checks']
    else:
        blockers.append('missing_evidence')
    for key, kind in sorted(required.items()):
        row=proof.get(key,{})
        require(isinstance(row,dict),'Неверная запись проверки')
        status=row.get('status','NOT RUN')
        require(status in ('PASS','FAIL','BLOCKED','NOT RUN'),'Неизвестный статус проверки')
        if status=='PASS':
            name=row.get('log')
            valid=(words(name) and re.fullmatch(r'[A-Za-z0-9_-]{1,120}\.(?:log|txt|json)',name)
                   and name!='evidence.json' and not Path(name).is_reserved() and valid_sha(row.get('sha256'))
                   and row.get('kind')==kind and (kind!='manual' or words(row.get('observer'))))
            if valid:
                path=local(root,home.relative_to(root).as_posix()+'/'+name)
                valid=path.is_file() and path.stat().st_size>0 and sha(path)==row['sha256'].lower()
            if not valid:
                status='INVALID EVIDENCE'
        statuses[key]=status
        if status!='PASS':
            blockers.append(key)
    if snapshot(root)!=target:
        blockers.append('concurrent_change')
    return dict(task=task, snapshot=target, review_digest=digest(review) if review else None,
                map_verified=state['ok'],required=required,statuses=statuses,blockers=blockers,
                evidence_recorded=not blockers,evidence_file=record.relative_to(root).as_posix(),
                result='incomplete' if blockers else 'ready_for_human_review',
                note='Проверены заявленные статусы и хеши журналов. Содержание и фактический запуск подтверждает проверяющий.')
