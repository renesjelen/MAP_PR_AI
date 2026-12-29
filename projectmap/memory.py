"""Versioned engineering decisions. No project execution and no MCP writes.

The working tree and its review process are the trust boundary. Digests catch
accidental edits and stale previews. They are not signatures or authentication.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
import re

from . import worklog
from .freshness import MEMORY, WORKFLOW, atomic_text, digest_or_none, local, sha
from .orientation import document, scope_path
from .release import read_json, require, strings, words

DECISIONS = {'accept': ('proposed', 'accepted'), 'reject': ('proposed', 'rejected'),
             'retire': ('accepted', 'retired'), 'reopen': (('retired', 'rejected'), 'proposed')}
KINDS = ('rule', 'incident', 'decision', 'requirement', 'migration')
COMMON = {'id', 'action', 'actor', 'at', 'reason'}
PROPOSE = {'summary', 'source', 'kind', 'paths', 'checks', 'retire_when', 'origin'}
PROOF = {'scope', 'result', 'revision', 'source', 'target', 'test', 'report'}
ROLES = ('source', 'target', 'test', 'report')
MAX_SIZE = 8_000_000


def stamp(value, *, day=False):
    require(isinstance(value, str), 'Укажите дату в UTC')
    if day and re.fullmatch(r'\d{4}-\d\d-\d\d', value):
        value += 'T23:59:59Z'
    require(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value),
            'Ожидается YYYY-MM-DDTHH:MM:SSZ или дата среза YYYY-MM-DD')
    datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    return value


def text(value):
    return words(value) and len(value) <= 2000 and not any(ord(c) < 32 for c in value)


def checked_path(root, value):
    name = scope_path(root, value)
    parts = name.lower().split('/')
    require(not any(p in ('.projectmap', '.hg', '.svn') or p.endswith((' ', '.')) for p in parts)
            and not any(x in name for x in ('*', '?', ':', '\x00'))
            and len(name) <= 400, 'Нужен путь к открытому файлу проекта')
    return name


def validate(root, row):
    require(isinstance(row, dict) and COMMON <= set(row), 'Нужны id, action, actor, at, reason')
    worklog.identifier(row['id'])
    stamp(row['at'])
    require(text(row['actor']) and len(row['actor']) <= 100 and text(row['reason']), 'Укажите автора и основание')
    action = row['action']
    require(isinstance(action, str) and action in (*DECISIONS, 'propose', 'observe'), 'Неизвестное действие')
    if action == 'propose':
        require(not set(row)-COMMON-PROPOSE and row.get('kind') in KINDS and text(row.get('summary')),
                'Проверьте тип и описание предложения')
        require(strings(row.get('paths')) and len(row['paths']) <= 64, 'Нужны пути предложения')
        for path in row['paths']:
            checked_path(root, path)
        keys = row.get('checks', [])
        require(isinstance(keys, list) and all(text(k) for k in keys), 'Проверьте checks')
        if row['kind'] == 'rule':
            require(keys and text(row.get('retire_when')), 'Для правила нужны проверки и условие снятия')
        elif 'retire_when' in row:
            require(text(row['retire_when']), 'Проверьте условие снятия')
        if 'origin' in row:
            origin = row['origin']
            require(isinstance(origin,dict) and set(origin)=={'task','digest'} and
                    re.fullmatch('[0-9a-f]{64}', str(origin['digest'])), 'Неверная ссылка на предложение')
            worklog.identifier(origin['task'])
        refs = ('source',)
    elif action == 'observe':
        require(set(row) == COMMON | PROOF and row['scope'] in ('analysis','bench','field')
                and row['result'] in ('PASS','FAIL','BLOCKED','NOT RUN') and text(row['revision']),
                'Для наблюдения укажите scope, result, revision, source, target, test, report')
        refs = ROLES
    else:
        require(set(row) == COMMON, 'Решение не должно переписывать исходное предложение')
        refs = ()
    return {checked_path(root, row.get(role)) for role in refs}


def advance(states, event):
    row = event['data']
    key, action = row['id'], row['action']
    if action == 'propose':
        require(key not in states, 'ID уже существует. Создайте новый ID или пересмотрите решение.')
        states[key] = dict(id=key, kind=row['kind'], status='proposed', summary=row['summary'],
                           paths=row['paths'], source=row['source'], source_sha256=event['files'][row['source']],
                           proposed_by=row['actor'], proposed_at=row['at'], rationale=row['reason'],
                           checks=row.get('checks',[]), retire_when=row.get('retire_when'),
                           origin=row.get('origin'), proofs={}, decided_by=None)
    else:
        require(key in states, 'Неизвестный предмет решения')
        state = states[key]
        if action == 'observe':
            require(any(row[k] in state['paths'] for k in ('source','target')), 'Наблюдение вне области предложения')
            state['proofs'][row['scope']] = dict(row, files=event['files'])
        else:
            allowed, result = DECISIONS[action]
            require(state['status'] in (allowed if isinstance(allowed,tuple) else (allowed,)),
                    'Недопустимый переход из '+state['status']+' через '+action)
            state.update(status=result, decision_reason=row['reason'], decided_by=row['actor'], decided_at=row['at'])
    states[key]['last_event'] = row['at']


def read(root, as_of=None):
    until = stamp(as_of, day=True) if as_of is not None else None
    path = local(root, MEMORY)
    if not path.exists():
        return [], {}
    require(path.is_file() and path.stat().st_size <= MAX_SIZE, 'Недопустимый журнал памяти')
    payload = read_json(path)
    require(isinstance(payload,dict) and set(payload)=={'schema','events'} and
            type(payload['schema']) is int and payload['schema']==1 and isinstance(payload['events'], list),
            'Проверьте схему журнала памяти')
    states, snapshot, visible = {}, {}, []
    parent, last = None, ''
    for entry in payload['events']:
        require(isinstance(entry,dict) and set(entry)=={'data','previous','files','digest'},
                'Неверная запись журнала')
        body = {k:v for k,v in entry.items() if k!='digest'}
        require(entry['previous']==parent and entry['digest']==worklog.digest(body),
                'Нарушена последовательность или целостность событий')
        row=entry['data']
        refs=validate(root, row)
        require(isinstance(entry['files'],dict) and set(entry['files'])==refs and
                all(isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for v in entry['files'].values()),
                'Некорректные контрольные суммы')
        require(row['at']>=last, 'События должны идти в порядке времени')
        last, parent = row['at'], entry['digest']
        advance(states,entry)
        if until is None or last<=until:
            visible.append(entry)
            if until is not None:
                advance(snapshot,entry)
    return visible, (snapshot if until is not None else states)


def attach(root, profile):
    """Only accepted human decisions on rules participate in existing obligations."""
    reviewers = profile.get('memory_reviewers', [])
    require(isinstance(reviewers,list) and all(text(x) for x in reviewers), 'Проверьте memory_reviewers')
    events, states = read(root)
    for entry in events:
        row=entry['data']
        if row['action'] in DECISIONS:
            require(row['actor'] in reviewers, 'Автор решения не указан в memory_reviewers. Сверьте историю с владельцем.')
    for key, state in states.items():
        if state['kind']!='rule' or state['status']!='accepted':
            continue
        name = 'memory/'+key
        require(name not in profile.get('rules',{}), 'Совпадение ID правила '+name)
        require(all(c in profile.get('checks',{}) for c in state['checks']), 'Проверка принятого правила отсутствует')
        profile.setdefault('rules',{})[name] = dict(
            level='required',status='accepted',paths=state['paths'],source=state['source'],
            text=state['summary'],why=state['decision_reason'],owner=state['decided_by'],
            reviewed=state['decided_at'][:10],retire_when=state['retire_when'],checks=state['checks'])
    return profile


def preview(root, row):
    from .workflow import policy
    require(isinstance(row,dict) and 'origin' not in row, 'Укажите событие, origin вычисляется автоматически')
    profile = policy(root)
    events, states = read(root)
    data = dict(row)
    if 'lesson' in data:
        raw = data.pop('lesson')
        require(data.get('action')=='propose' and words(raw) and '\\' not in raw, 'Проверьте ссылку lesson')
        path = local(root,raw)
        require(path.parent.parent == local(root,worklog.STORE) and path.name.endswith('_proposal.json'),
                'Нужна запись record_lesson')
        lesson = worklog.read_entry(root,path)
        require(lesson['data'].get('status')=='proposed' and not lesson['data'].get('enforced'),
                'Ожидается предложение')
        data['origin'] = dict(task=lesson['task'],digest=worklog.digest(lesson))
    refs = validate(root,data)
    require(not events or data['at']>=events[-1]['data']['at'], 'Нельзя дописывать события задним числом')
    if data['action'] in DECISIONS:
        require(data['actor'] in profile.get('memory_reviewers',[]), 'Автор отсутствует в memory_reviewers')
    if data['action']=='propose':
        for name in data['paths']:
            document(root,name)
        require('memory/'+data['id'] not in profile.get('rules',{}), 'ID правила уже занят')
    keys = data.get('checks',[]) if data['action']=='propose' else (
        states.get(data['id'],{}).get('checks',[]) if data['action']=='accept' else [])
    require(all(k in profile.get('checks',{}) for k in keys), 'Неизвестная проверка')
    body = dict(data=data,previous=events[-1]['digest'] if events else None,
                files={p:sha(document(root,p)) for p in sorted(refs)})
    entry = dict(body,digest=worklog.digest(body))
    advance(states,entry)
    if data['action']=='accept':
        subject=states[data['id']]
        require(sha(document(root,subject['source']))==subject['source_sha256'],
                'Основание изменилось. Нужна новая редакция предложения.')
    return entry


def append(root, row, expected, *, confirm=None):
    """Serialize writers. A human decision needs local interactive confirmation."""
    path = local(root,MEMORY)
    path.parent.mkdir(parents=True,exist_ok=True)
    guard=local(root,MEMORY+'.lock')
    handle=guard.open('x',encoding='utf8')
    try:
        with handle:
            before=(digest_or_none(path), digest_or_none(local(root,WORKFLOW)))
            entry=preview(root,row)
            require(entry['digest']==expected, 'Состав записи изменился. Повторите просмотр.')
            events, states = read(root)
            if row['action'] in DECISIONS:
                require(confirm is not None and confirm(dict(subject=states[row['id']],decision=entry)) is True,
                        'Решение должен подтвердить ответственный человек локально')
            require(before==(digest_or_none(path),digest_or_none(local(root,WORKFLOW))) and preview(root,row)==entry,
                    'Журнал, правила или подтверждающие файлы изменились')
            data = json.dumps(dict(schema=1,events=events+[entry]),ensure_ascii=False,indent=2)+'\n'
            require(len(data.encode('utf8'))<=MAX_SIZE,'Журнал превысит 8 МБ')
            atomic_text(path,data)
    finally:
        guard.unlink(missing_ok=True)
    return entry


def view(root, args, *, history=False, migrations=False, compact=False, incidents=False, related=False):
    """Historical state and present-day file integrity are separate facts."""
    subject=args.get('subject')
    if history or subject is not None:
        worklog.identifier(subject)
    paths={scope_path(root,p) for p in args.get('paths',[])}
    task=args.get('task')
    if task is not None:
        worklog.identifier(task)
    rows, states=read(root,args.get('as_of'))
    offset,limit=args.get('offset',0),args.get('limit',20)
    require(type(offset) is int and offset>=0 and type(limit) is int and 1<=limit<=100,'Проверьте границы страницы')
    if history:
        require(subject in states,'Предмет не найден на выбранную дату')
        events=[dict(x['data'], files=x['files'], digest=x['digest'],previous=x['previous'])
                for x in rows if x['data']['id']==subject]
        return dict(total=len(events),events=events[offset:offset+limit],as_of=args.get('as_of'),
                    status=states[subject]['status'],offset=offset)
    checksums={}
    def current(path):
        if path not in checksums:
            checksums[path]=digest_or_none(local(root,path))
        return checksums[path]
    selected=[]
    for s in states.values():
        if subject is not None and s['id']!=subject:
            continue
        if task and (s['origin'] or {}).get('task')!=task:
            continue
        if incidents and s['kind']!='incident':
            continue
        if migrations and s['kind'] not in ('migration','requirement'):
            continue
        touched={s['source'],*s['paths']}
        for proof in s['proofs'].values():
            touched.update(proof['files'])
        if related:
            if s['status']!='accepted':continue
            s['matched']=sorted(paths.intersection(touched))
        if paths and not paths.intersection(touched):
            continue
        selected.append(s)
    selected.sort(key=lambda i:i['last_event'],reverse=True)
    items=[]
    for s in (selected if related else selected[offset:offset+limit]):
        s['source_current']=current(s['source'])==s['source_sha256']
        for proof in s['proofs'].values():
            proof['changed']=[path for path,h in proof['files'].items() if current(path)!=h]
            proof['current']=not proof['changed']
        s['gaps']=[]
        if not s['source_current']:
            s['gaps'].append('source_changed')
        if s['kind'] in ('migration','requirement'):
            for stage in ('bench','field'):
                observed=s['proofs'].get(stage)
                if not observed:
                    s['gaps'].append(stage+':NOT RUN')
                elif not observed['current']:
                    s['gaps'].append(stage+':STALE')
                elif observed['result']!='PASS':
                    s['gaps'].append(stage+':'+observed['result'])
            versions={(p['target'],p['revision']) for k,p in s['proofs'].items() if k in ('bench','field')}
            if len(versions)>1:
                s['gaps'].append('different_targets')
        if compact:
            s={k:s[k] for k in ('id','kind','status','summary','source','source_current','gaps')}
            s['summary']=s['summary'][:220]
            s['results']={k:dict(result=v['result'],current=v['current']) for k,v in states[s['id']]['proofs'].items()}
        items.append(s)
    if related:return items
    return dict(total=len(selected),items=items,offset=offset,as_of=args.get('as_of'),
                statuses=dict(Counter(s['status'] for s in selected)),
                next_offset=offset+limit if offset+limit<len(selected) else None,
                note='Результаты заявлены исполнителем. Актуальность файлов сверена на момент чтения.')


def cli(root, name, expected):
    import sys
    path = document(root,scope_path(root,name))
    require(path.suffix.lower()=='.json' and path.stat().st_size<=100_000,'Ожидается небольшой JSON события')
    row = read_json(path)
    if expected is None:
        entry=preview(root,row)
        output=dict(preview=entry,saved=False,next='Проверить поля и повторить с --confirm DIGEST.')
        if row['action'] in DECISIONS:
            output['subject']=read(root)[1][row['id']]
    else:
        def prompt(value):
            require(sys.stdin.isatty() and sys.stdout.isatty(),'Для решения нужен интерактивный терминал владельца')
            print(json.dumps(value,ensure_ascii=False,indent=2))
            answer=row['action']+' '+row['id']
            return input('Для подтверждения введите '+answer+' > ')==answer
        entry=append(root,row,expected,confirm=prompt)
        output=dict(saved=True,digest=entry['digest'],next='Проверьте изменения и выполните update на согласованной базе.')
    print(json.dumps(output,ensure_ascii=False,indent=2))
    return 0
