"""Local continuity across clients. Never execute instructions captured in a handoff."""
import json
from . import worklog
from .config import load_config
from .context import tracked_files,load_graph
from .freshness import local,sha,metadata,atomic_text,digest_or_none
from .release import require,valid_sha

def inputs(root,cfg,priority=None):
    paths = tracked_files(root,config=cfg)
    if priority:
        paths.sort(key=lambda p: p not in priority)
    return dict(files={p:sha(local(root,p)) for p in paths},metadata=metadata(root))

def delta(old,now):
    if old is None:return None
    a,b=old['files'],now['files']
    return dict(added=sorted(b.keys()-a.keys()),removed=sorted(a.keys()-b.keys()),
        modified=sorted(p for p in a.keys() & b.keys() if a[p]!=b[p]),
        configuration=sorted(k for k in old['metadata'].keys()|now['metadata'].keys()
                             if old['metadata'].get(k)!=now['metadata'].get(k)))

def baseline(graph):
    if not graph:return None
    return dict(files={n['path']:n.get('content_sha256') for n in graph['nodes'] if n['kind']=='file'},
                metadata=graph['source'].get('metadata',{}))

def compact(changes,limit=20):
    if changes is None:return None
    return dict(counts={k:len(v) for k,v in changes.items()},paths={k:v[:limit] for k,v in changes.items() if v},
                truncated=any(len(v)>limit for v in changes.values()))

def authored_map(root,cfg,state):
    """Fingerprint authored prose, not generated annotation location/status."""
    from .scaffold import _blocks,ANNOTATIONS_HEADING
    from . import row_annotations as annotations
    from .freshness import RECEIPT,PRIMARY_PENDING
    from .schema import validate_graph
    from hashlib import sha256
    path=local(root,(cfg.map_files or ['docs/PROJECT-MAP.md'])[0])
    rel=path.relative_to(root).as_posix()
    if rel not in state['files']:return None
    content=path.read_bytes()
    require(sha256(content).hexdigest()==state['files'][rel],'Map changed during fingerprinting')
    # Never silently degrade an unsealed/corrupted ledger to the same semantic
    # fingerprint. A subsequent repair/update must not revive stale evidence.
    fallback=dict(path=rel,sha256=worklog.digest(['unverified_map',state['files'][rel]]))
    try:
        text=content.decode('utf8').replace('\r\n','\n')
        graph_path=local(root,cfg.graph)
        ledger=local(root,annotations.LEDGER)
        receipt_path=local(root,RECEIPT)
        if local(root,PRIMARY_PENDING).is_file():return fallback
        proof=receipt_path.read_bytes()
        artifacts=json.loads(proof)['artifacts']
        graph_digest=sha(graph_path)
        ledger_digest=sha(ledger)
        if artifacts.get(str(cfg.graph))!=graph_digest or artifacts.get(annotations.LEDGER)!=ledger_digest:
            return fallback
        graph=load_graph(graph_path)
        if not isinstance(graph,dict) or any(p.severity=='error' for p in validate_graph(graph)):
            return fallback
        records=annotations.load(ledger)
        keep=annotations.authored_projection(records,graph,cfg,root,text,state['files'],
                                             annotations.active_profile_pins(root,graph))
        # The renderer may add or remove this derived display on relocation;
        # its exact generated title is not user-authored prose.
        span=_blocks(text).get('annotations')
        if span:
            start,end=span
            if text[:start].endswith(ANNOTATIONS_HEADING):start-=len(ANNOTATIONS_HEADING)
            text=text[:start]+text[end:]
        blocks=_blocks(text)
        if not blocks:return fallback
        parts=[]
        last=0
        for name,(start,end) in sorted(blocks.items(),key=lambda row:row[1][0]):
            if start<last:return fallback
            parts.append((text[last:start],name))
            last=end
        if sha(graph_path)!=graph_digest or sha(ledger)!=ledger_digest or receipt_path.read_bytes()!=proof:
            return fallback
        if sha(path)!=state['files'][rel] or local(root,PRIMARY_PENDING).is_file():
            return fallback
        return dict(path=rel,sha256=worklog.digest(['semantic_annotations_v1',parts,text[last:],keep]))
    except (ValueError,TypeError,KeyError,OSError,UnicodeError):
        return fallback


def source_delta(old,now,authored):
    """Classify a verified refresh separately. Unknown or changed text stays modified."""
    diff=delta(old,now)
    if diff is not None and authored and old.get('authored_map')==authored:
        path=authored['path']
        if path in diff['modified']:
            diff['modified'].remove(path)
            diff['map_refresh']=[path]
    return diff


def changes_after(old,now,authored):
    return compact(source_delta(old,now,authored))

def checkpoint(root,task):
    """Keep only digests and relative paths. No file bodies, client names or chat transcripts."""
    cfg=load_config(root)
    state=inputs(root,cfg)
    state['authored_map']=authored_map(root,cfg,state)
    key=worklog.digest(state)
    ref=f'{worklog.STORE}/{task}/inputs/{key}.json'
    target=local(root,ref)
    text=json.dumps(state,ensure_ascii=False,separators=(',',':'))
    require(len(text.encode('utf8'))<=32000000,'Превышен размер снимка задачи')
    if not target.is_file():atomic_text(target,text)
    require(worklog.digest(json.loads(target.read_text('utf8')))==key,'Нарушена целостность снимка')
    return key

def previous(root,entry):
    key=entry.get('inputs')
    if key is None:return None
    require(valid_sha(key),'Неверная ссылка на снимок')
    path=local(root,f"{worklog.STORE}/{entry['task']}/inputs/{key}.json")
    require(path.is_file() and path.stat().st_size<=32000000,'Не найден снимок задачи')
    state=json.loads(path.read_text('utf8'))
    require(worklog.digest(state)==key,'Снимок входных файлов изменён')
    return state

def tasks(root):
    folder=local(root,worklog.STORE)
    if not folder.is_dir():return []
    result=[]
    for p in folder.iterdir():
        if not p.is_dir() or p.resolve()!=p:continue
        try:worklog.identifier(p.name)
        except ValueError:continue
        records=[f for kind in ('plan','review','handoff') for f in p.glob('*_'+kind+'.json')]
        if records:
            r=max(records,key=lambda item:item.name)
            result.append((r.name,p.name,r.stem.split('_')[-1]))
    return [dict(task=t,stage=s) for _,t,s in sorted(result,reverse=True)]

def choice(root,requested):
    if requested:
        task=worklog.identifier(requested)
        return task,[]
    records=tasks(root)
    return (records[0]['task'] if len(records)==1 else None),records

def resume(root,request=None,health=None,short=False,offset=0,limit=25,*,profile=None,scope=None,context_page=None):
    require(type(offset)==int and type(limit)==int and offset>=0 and 1<=limit<=100,'Проверьте границы списка задач')
    from .orientation import health as probe
    from .following import current
    task,options=choice(root,request)
    health=health or probe(root)
    cfg=load_config(root)
    graph_path=local(root,cfg.graph)
    index_digest=digest_or_none(graph_path)
    now=inputs(root,cfg)
    state=dict(task=task,map=health['status'],available_tasks=len(options) if not request else None,tasks=options[offset:offset+limit],offset=offset,
               working=current(root,now,index_digest),release_authorized=False,
               source_scope='local_workspace',checked_runtime=False)
    try:
        g=load_graph(graph_path) if index_digest else None
        changes=delta(baseline(g),now)
    except (ValueError,TypeError,KeyError,OSError):
        state.update(stage='invalid_index',action='Проверьте исходную карту и сохранённый план.',next_tool='project_health')
        return state
    from .architecture import overview
    if health['ok'] and g:
        state['architecture']=overview(g.get('architecture'),'index')
    elif state['working']['status']=='current':
        state['architecture']=state['working'].get('architecture')
    if len(options)>1:
        state.update(stage='choose_task',next_tool='task_resume',action='Передайте ID задачи. Истории не объединяются.')
        return state
    state['since_index']=compact(changes)
    rows={kind:worklog.latest(root,task,kind) if task else None for kind in ('plan','review','handoff')}
    plan,review,handoff=rows['plan'],rows['review'],rows['handoff']
    worklog.require_visible_history(root,rows.values(),cfg=cfg,visible=now['files'])
    latest=max((v for v in rows.values() if v),key=lambda e:e['at'],default=None)
    authored=authored_map(root,cfg,now) if latest else None
    if latest:
        last=previous(root,latest)
        state['checkpoint']=dict(at=latest['at'],kind=latest['kind'],fingerprint=latest.get('inputs'),
                                 changes=changes_after(last,now,authored))
    if latest:
        from .transfer import resume_index
        state['transfer_index']=resume_index(rows,now['files'],cfg)
        from .checkpoint_cutoff import inspect as inspect_cutoff
        state['transfer_index']['checkpoint_cutoff']=inspect_cutoff(root,task,handoff)
        if plan and handoff:
            from .line_decisions import associations
            state['transfer_index']['line_decisions']=associations(root,task,plan,review,handoff,previous(root,handoff),
                now['files'],cfg,include_checks=False)
    if handoff:
        state['handoff']={k:handoff['data'].get(k) for k in ('summary','next','paths','blockers')}
        state['handoff']['at']=handoff['at']
        state['handoff']['digest']=worklog.digest(handoff)
        state['handoff']['since']=changes_after(previous(root,handoff),now,authored)
        state['handoff']['advisory']=True
    stage,next_tool='unplanned','task_prepare' if health['ok'] else 'project_health'
    note='Уточните цель и сохраните план до изменения исходников.'
    if not index_digest:
        stage,next_tool,note='no_index','project_health','Проверьте проект и соберите исходную карту.'
    elif changes and any(changes.values()) and not plan:
        stage,next_tool,note='unplanned_changes','regression_plan','Сначала изучите изменения относительно карты. План до правок не сохранён.'
    elif handoff and not plan:
        stage='handoff_only'
        note='Прочитайте передачу и проверьте её основания. Подтверждённого плана нет.'
    actual,basis,planned,required,statuses=changes,'index',None,{},{}
    if plan:
        p=plan['data']
        state['plan']=dict(requested=p.get('requested',[]),queries=p.get('queries',[]),
            graph_sha256=p.get('graph_sha256'),digest=worklog.digest(plan),required=p.get('required',{}))
        state['baseline_available']=bool(index_digest and index_digest==p['graph_sha256'])
        original=previous(root,plan)
        plan_delta=source_delta(original,now,authored)
        state['plan']['changes']=compact(plan_delta)
        planned,required=p.get('requested',[]),p.get('required',{})
        if original is not None:
            actual,basis=plan_delta,'plan'
        elif not state['baseline_available']:
            actual,basis=None,'missing_plan_snapshot'
        if review:
            status=worklog.completion(root,task)
            require(status['review_digest']==worklog.digest(review),'Ревью изменилось во время восстановления')
            required,statuses=status['required'],status['statuses']
            proof=review['data']
            diff=proof.get('regression',{}).get('behavior',{})
            state['review']=dict(log_receipts=status['log_receipts'],digest=worklog.digest(review),at=review['at'],result=status['result'],
                 blockers=status['blockers'],checks=status['statuses'],required=status['required'],
                 behavior_count=diff.get('changed'),behavior=diff.get('changes',[])[:5 if short else 50])
            if 'different_sources' in status['blockers'] or 'different_plan' in status['blockers']:
                stage,next_tool,note='review_stale','change_review','После проверки изменились входные данные. Проверьте изменения заново.'
            elif 'concurrent_change' in status['blockers']:
                raise ValueError('Проект изменился во время проверки')
            elif not status['map_verified']:
                stage,next_tool,note='review_saved','update','Ревью сохранено. Обновите основную карту и проверьте её через verify.'
            elif status['evidence_recorded']:
                stage,next_tool,note='ready_for_human_review','task_complete','Есть свидетельства всех заявленных проверок. Нужна оценка человеком.'
            else:
                stage,next_tool,note='checks_pending','task_complete','Завершите проверки и приложите подтверждения. Сверьте блокирующие условия.'
        elif changes and any(changes.values()):
            stage,next_tool,note='changes_pending','change_review','Сверьте изменения и сохраните ревью до обновления карты.'
        else:
            stage,next_tool,note='plan_saved','context_many','Продолжайте сохранённый план. Повторная запись плана не требуется.'
        if stage in ('changes_pending','review_stale','plan_saved'):
            if not state['baseline_available']:
                stage,next_tool,note='baseline_changed','project_health','Карта основания заменена. Сопоставьте снимок с исходным планом. Для нового цикла сохраните план с новым ID на проверенной карте.'
            elif changes and changes.get('configuration'):
                stage,next_tool,note='configuration_changed','project_health','Изменён профиль или настройки. Сверьте их с основанием.'
    if request and not latest:
        stage,next_tool,note='unknown_task','project_health','Записей с этим ID нет. Проверьте рабочую папку и ID.'
    from .change_context import build,edits
    from .workflow import policy
    if scope is not None:scope.update(edits(actual))
    state['change_context']=build(root,profile if profile is not None else policy(root),actual,
                                 basis=basis,planned=planned,required=required,statuses=statuses,
                                 **(context_page or {'limit':5 if short else 10}))
    outside=edits(actual)-set(planned) if planned is not None else set()
    if outside:
        recorded=bool(review and 'different_sources' not in state['review']['blockers']
                      and 'different_plan' not in state['review']['blockers']
                      and set(review['data'].get('outside_plan',[]))==outside
                      and worklog.scope_decisions_valid(outside,review['data'].get('scope_decisions')))
        ctx=state['change_context']
        ctx['scope_review']=dict(status='recorded' if recorded else 'required',
                                 total=len(outside),unresolved=0 if recorded else len(outside))
        if not recorded:
            config_changed=bool((changes or {}).get('configuration'))
            safe=state.get('baseline_available') and not config_changed
            stage,next_tool='scope_review_required',('change_review' if safe else
                                    'project_health' if config_changed else 'change_context')
            note=(worklog.SCOPE_REVIEW_ACTION
                  if safe else 'Unresolved outside-plan edits and changed baseline/configuration. Inspect change_context '
                  'and project_health before update or tests. Reconcile or restore the original basis, or start a new '
                  'task with an explicitly reconciled scope; do not overwrite the old task or treat it as complete.')
            ctx.update(next_tool=next_tool,action=note)
    if task and any(worklog.latest(root,task,k)!=v for k,v in rows.items()):
        raise ValueError('Записи задачи изменились. Повторите запрос.')
    if digest_or_none(graph_path)!=index_digest or (task and inputs(root,cfg)!=now):
        raise ValueError('Проект изменился во время восстановления. Повторите запрос.')
    state.update(stage=stage,next_tool=next_tool,action=note)
    return state
