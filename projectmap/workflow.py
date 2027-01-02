"""Portable project guidance, incident memory and evidence-aware task lifecycle."""
from __future__ import annotations

import json
from datetime import date

from . import worklog, memory, brief
from .config import glob_to_regex, load_config
from .freshness import WORKFLOW, local, metadata, sha
from .orientation import discover, document, health, instructions, scope_path
from .regression import regression_plan
from .release import read_json, require, strings, words

S = {'type':'string','minLength':1}
L = {'type':'array','items':S,'minItems':1,'maxItems':32}
PATHS = {'paths':L}
START = dict(PATHS,task=S)
SCOPE = dict(START,queries=L,profile=S)
PAGING = dict(as_of=S,subject=S,offset={'type':'integer','minimum':0},
              limit={'type':'integer','minimum':1,'maximum':100})
MEMORY_VIEW = dict(START,**PAGING)
SLICE = {k:PAGING[k] for k in ('offset','limit')}
TOOLS = {
    'change_context':('Решения, инциденты и незакрытые проверки по реальным правкам, включая выход за план.',dict(SLICE,task=S)),
    'task_resume':('Продолжить локальную задачу по журналу, файлам и проверкам после смены агента.',dict(SLICE,task=S)),
    'architecture_map':('Подсистемы и основания, файлы, связи, тесты. Режимы groups, files, dependencies, tests.',dict(SLICE,query=S,mode=S)),
    'process_map':('Действие через интерфейс, HTTP, проверки и изменения данных. Режимы maintain, migrate, evidence, dataflow (field=parameter or dotted attribute).',dict(SLICE,query=S,mode=S,field=S)),
    'behavior_map':('Режимы запуска, порядок обработчиков, явные условия отказа и ответы.',dict(SLICE,query=S,mode=S)),
    'project_knowledge':('Источники проекта, декларации, связи, решения, ограничения и инвентарь до построения графа. mode=annotations: сохранённые описания и нерешённые привязки по проверенному индексу.',dict(SLICE,query=S,mode=S)),
    'entity_atlas':('Сущность, обработчики, проверки прав, обращения к данным и статические связи тестов.',dict(SLICE,query=S,mode=S)),
    'function_history':('Коммиты, затрагивающие строки функции в текущей версии Git.',dict(query=S,limit=PAGING['limit'])),
    'project_memory':('Решения, требования и инциденты на дату, по файлам или задаче.',MEMORY_VIEW),
    'decision_history':('История одного решения с основаниями и авторами. Нужен subject.',PAGING),
    'migration_status':('Перенос требований, исходник, реализация и результаты по средам.',MEMORY_VIEW),
    'agent_start':('Как подключиться, что прочесть и проверить, с чего продолжить. mode=return для восстановления задачи.', dict(START,mode={'type':'string','enum':['return']})),
    'project_overview':('Назначение, активная версия, точки входа и инструкции.',PATHS),
    'project_environment':('Языки, манифесты, наличие Git и тестов.',{}),
    'project_commands':('Команды и источники без выполнения.',{}),
    'project_health':('Актуальность индекса и профиля. Без автоматической индексации.',{}),
    'applicable_rules':('Принятые правила по путям, символам и изменениям.',SCOPE),
    'known_incidents':('Факты, причины и регрессии из истории этих компонентов.',SCOPE),
    'impact_analysis':('Влияние изменений по компонентам, маршрутам и данным двух графов.',SCOPE),
    'task_prepare':('Подготовка задачи, зависимости и обязательные проверки.',dict(SCOPE,compact={'type':'boolean'},check_ids=dict(L,description='Additional stable test IDs for this plan; no commands.'),check_commands={'type':'object','description':'Optional pre-edit local execution contracts by full check ID: argv, expect, timeout, dependencies. No execution via MCP.'})),
    'change_review':('Сверка плана с изменениями до update.',dict(SCOPE,compact={'type':'boolean'},scope_decisions={'type':'object','description':'Exact outside-plan paths mapped to explicit include: reason decisions; save only after reconciling scope.'})),
    'task_complete':('Проверить наличие доказательств, без допуска релиза.',{'task':S}),
    'record_lesson':('Подготовить предложение урока. Для записи требуется CLI --save.',dict(START,summary=S,source=dict(S,description='Visible authored document path. A saved lesson is a proposal, never owner approval.'),reason=S)),
    'agent_handoff':('Прочитать или подготовить передачу задачи. Для записи требуется CLI --save.',dict(START,summary=S,next=S,note_refs={'type':'array','items':{'type':'object','required':['kind','path','line','sha256'],'properties':{'kind':{'type':'string','enum':['goal','constraint','hypothesis','failed_hypothesis','question','risk','last_result','next_effect','decision','rejected_option','rejection_reason']},'path':S,'line':{'type':'integer','minimum':1},'sha256':{'type':'string','pattern':'^[0-9a-fA-F]{64}$'}},'additionalProperties':False},'maxItems':64,'description':'Unscoped saved CLI handoff only. Write an authored, visible note first, then include exact file SHA256 and 1-based line. Or supply visible .md paths with [map:TASK:goal], [map:TASK:decision], [map:TASK:last_result], [map:TASK:next_effect] at line start. Omission retains existing refs. Explicit array replaces them. Never approval.'})),
}
for _name in brief.ENABLED:
    _desc,_spec=TOOLS[_name]
    TOOLS[_name]=(_desc+' max_tokens для сводки, since для изменений с receipt.',dict(_spec,**brief.OPTIONS))
READ = {'project_commands','project_environment','project_health','agent_start','project_overview'}


def dictionary(obj, field):
    value=obj.get(field,{})
    require(isinstance(value,dict) and all(words(k) for k in value),field+': ожидается словарь')
    return value


def policy(root):
    path=local(root,WORKFLOW)
    if not path.is_file():
        return memory.attach(root,{})
    require(path.stat().st_size<=1_000_000,'Слишком большой workflow.json')
    d=read_json(path)
    require(isinstance(d,dict) and type(d.get('schema')) is int and d['schema']==1 and
            not set(d)-{'schema','purpose','entrypoints','commands','rules','incidents','checks','memory_reviewers'},
            'Проверьте схему workflow.json')
    require('purpose' not in d or words(d['purpose']),'Укажите назначение проекта')
    for value in dictionary(d,'entrypoints').values():
        document(root,value)
    checks=dictionary(d,'checks')
    for key, check in checks.items():
        require(isinstance(check,dict) and set(check)=={'title','kind'} and words(check['title'])
                and check['kind'] in ('manual','auto'),key+': нужны title и kind')
    for field in ('commands','rules','incidents'):
        for key,row in dictionary(d,field).items():
            require(isinstance(row,dict),key+': ожидается объект')
            document(root,row.get('source'))
            if field=='commands':
                require(set(row)=={'command','source','kind','cwd'} and words(row.get('command'))
                        and '\n' not in row['command'] and '\r' not in row['command']
                        and row['kind'] in ('test','build','check','run','setup','stop'),key+': неверная команда')
                document(root,row['cwd'],directory=True)
                continue
            common={'source','paths','status','checks'}
            require(strings(row.get('paths')) and all(len(p)<=240 and p.count('*')<=8 and
                    '..' not in p and not p.startswith('/') and ':' not in p and '\\' not in p
                    for p in row['paths']),key+': нужны маски paths')
            require(isinstance(row.get('checks',[]),list) and all(words(k) and k in checks
                    for k in row.get('checks',[])),key+': неизвестная проверка')
            if field=='rules':
                require(not set(row)-common-{'text','why','owner','reviewed','retire_when','level'} and
                        all(words(row.get(k)) for k in ('text','why','owner','reviewed','retire_when'))
                        and row.get('level') in ('required','advice')
                        and row.get('status') in ('accepted','proposed','retired'),key+': некорректное правило')
                date.fromisoformat(row['reviewed'])
                require(row['level']!='required' or row['status']!='accepted' or row.get('checks'),
                        key+': обязательное правило требует проверку')
            else:
                require(not set(row)-common-{'summary','cause','fix','regression','evidence'} and
                        words(row.get('summary')) and words(row.get('regression')) and
                        row.get('status') in ('open','fixed','verified'),key+': некорректный инцидент')
                require(row.get('cause') is None or words(row['cause']),key+': неверная причина')
                if row['status']!='open':
                    require(words(row.get('fix')),key+': опишите исправление')
                if row['status']=='verified':
                    document(root,row.get('evidence'))
    return memory.attach(root,d)


def match(profile, paths):
    result={'rules':{},'incidents':{},'checks':{}}
    for group in ('rules','incidents'):
        for key,item in profile.get(group,{}).items():
            if group=='rules' and item['status']!='accepted':
                continue
            hits=sorted(p for p in paths if any(glob_to_regex(pattern).fullmatch(p) for pattern in item['paths']))
            if not paths or hits:
                result[group][key]=dict(item,matched=hits)
                for k in item.get('checks',[]):
                    result['checks'][k]=profile['checks'][k]
    return result


def registration(name):
    def handle(graph,args):
        return dispatch(name,graph,args)
    handle.workflow_read=True
    return handle


def register(server):
    from . import task_tools
    task_tools.REQUIRED['project_knowledge']=[]
    task_tools.REQUIRED['process_map']=[]
    task_tools.REQUIRED['behavior_map']=[]
    task_tools.REQUIRED['architecture_map']=[]
    task_tools.REQUIRED['task_resume']=[]
    task_tools.REQUIRED['change_context']=[]
    task_tools.REQUIRED['decision_history']=['subject']
    server.TOOLS=[t for t in server.TOOLS if t[0] not in TOOLS]
    for name,(description,schema) in TOOLS.items():
        server.TOOLS.append((name,description,schema.copy()))
        server.HANDLERS[name]=registration(name)
    if not server.INSTRUCTIONS.startswith('После перерыва'):
        server.INSTRUCTIONS='После перерыва в обычном проекте вызовите agent_start(mode="return"). Для нового проекта начните с agent_start(max_tokens=768). Повторяйте с since=receipt только если помните ответ. Для подробностей уберите оба параметра. '+server.INSTRUCTIONS


def analysis(g,args,profile,name,save):
    root,task=g.root,args.get('task')
    planned=worklog.latest(root,task,'plan') if task and name=='change_review' else None
    prior=worklog.latest(root,task,'review') if planned else None
    worklog.require_visible_history(root,[planned,prior])
    requested={scope_path(root,p) for p in args.get('paths',[])}
    params={k:args[k] for k in ('queries','profile') if k in args}
    if planned:
        base=planned['data']
        requested.update(base['requested'])
        if base['profile']:
            require(params.get('profile',base['profile'])==base['profile'],'Изменён профиль задачи')
            params['profile']=base['profile']
        params['queries']=list(dict.fromkeys(base['queries']+params.get('queries',[])))
    if not g.path.is_file():
        require(name in ('applicable_rules','known_incidents') and not params,
                'Для анализа нужен индекс на исходном состоянии')
        return match(profile,requested)
    require(local(root, load_config(root).graph)==g.path,'Некорректный путь графа')
    g.reload()
    if planned:
        require(sha(g.path)==base['graph_sha256'],'Базовый индекс изменён после планирования')
    if save and name=='task_prepare':
        require(health(root)['ok'],'Для фиксации плана требуется проверенная исходная карта до правок')
    start=worklog.snapshot(root) if save else None
    report=json.loads(regression_plan(g,params))
    paths=set(report['seeds']) | requested | set(report['outside_profile'])
    for tree in report['impact'].values():
        paths.update(tree)
    selected=match(profile,paths)
    if name in ('applicable_rules','known_incidents'):
        return selected
    from .change_context import build,edits
    if name=='impact_analysis':
        groups={}
        cfg=load_config(root)
        from .build import group_of
        indexed={n['path']:n['group'] for n in g.data['nodes'] if n['kind']=='file'}
        for p in sorted(paths):
            group=report['file_groups'].get(p) or indexed.get(p) or group_of(p,cfg)
            item=groups.setdefault(group,{'direct':[],'dependent':[],'inferred':[]})
            links=[tree[p] for tree in report['impact'].values() if p in tree]
            reason=('direct' if p in requested or p in report['seeds'] or p in report['outside_profile']
                    else 'inferred' if all(n['inferred'] for n in links) else 'dependent')
            item[reason].append(p)
        return dict(components=groups,change_context=build(root,profile,report['changes'],basis='index'),
                    processes=report['processes'],behavior=report['behavior'],symbols=report['symbols'],warnings=report['warnings'],
                    memory=memory.view(root,dict(paths=sorted(paths),limit=10),compact=True),
                    journeys=report['journey_order'],missing=report['without_test_witness'],
                    rules=list(selected['rules']),incidents=list(selected['incidents']),
                    changes=report['changes'],outside_profile=report['outside_profile'])
    selected['memory']=memory.view(root,dict(paths=sorted(paths),limit=10),compact=True)
    selected.update(profile=report['profile'],graph_sha256=report['graph_sha256'],
                    requested=sorted(requested|set(report['planned'].values())),queries=params.get('queries',[]),
                    instructions=instructions(root,paths),impacted_files=sorted(paths),
                    regression=report,plan_digest=worklog.digest(planned) if planned else None)
    selected['required']=worklog.obligations(selected)
    if name=='task_prepare' and 'check_ids' in args:
        import re as check_pattern
        ids=args['check_ids']
        require(len(set(ids))==len(ids) and all(check_pattern.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}',k) for k in ids),
                'Provide unique check IDs, not shell commands')
        selected['required'].update({'task/'+k:'auto' for k in ids})
    if name=='task_prepare' and 'check_commands' in args:
        from .check_runner import contracts
        selected['check_commands']=contracts(root,args['check_commands'],selected['required'])
    if planned:
        selected['required'].update(base['required'])
        # Re-review must not silently discard a check saved on an earlier iteration.
        if prior:
            require(prior['data']['plan_digest']==worklog.digest(planned),'Ревью относится к другому плану')
            selected['required'].update(prior['data']['required'])
        selected['outside_plan']=sorted(edits(report['changes'])-set(base['requested']))
    if name=='change_review':
        if 'scope_decisions' in args:
            require(planned and worklog.scope_decisions_valid(selected['outside_plan'],args['scope_decisions']),
                    'Scope decisions must cover exactly all current outside-plan files with include: reason.')
            selected['scope_decisions']=args['scope_decisions']
        selected['change_context']=build(root,profile,report['changes'],basis='index',
                  planned=base['requested'] if planned else None,required=selected['required'])
        outside=selected.get('outside_plan',[])
        if outside:
            recorded=bool(save and worklog.scope_decisions_valid(outside,selected.get('scope_decisions')))
            selected['scope_review']=dict(status='recorded' if recorded else 'required',
                                          total=len(outside),unresolved=0 if recorded else len(outside))
            if not recorded:
                selected.update(next_tool='change_review',action=worklog.SCOPE_REVIEW_ACTION)
                selected['change_context'].update(next_tool='change_review',action=selected['action'])
            selected['change_context']['scope_review']=selected['scope_review']
    if save:
        require(name!='change_review' or planned,'Нужна запись task_prepare --save до начала работы')
        require(name!='task_prepare' or not worklog.latest(root,task,'plan'),'Для нового плана нужен новый ID')
        require(start==worklog.snapshot(root),'Файлы изменились во время анализа')
        selected['snapshot']=start
    return selected


def dispatch(name,g,args,*,save=False):
    require(not set(args)-set(TOOLS[name][1]),'Неизвестный параметр '+name)
    returning=name=='agent_start' and 'mode' in args
    if returning:
        require(args['mode']=='return','Unknown agent_start mode')
        require(not {'profile','paths'}.intersection(args),'Use scoped agent_start without mode')
        args={k:v for k,v in args.items() if k!='mode'}
    opts={k:args[k] for k in brief.OPTIONS if k in args}
    if opts:args={k:v for k,v in args.items() if k not in opts}
    task=args.get('task')
    if task is not None or save or name=='task_complete':
        worklog.identifier(task)
    require(not save or name in worklog.KINDS,'Недоступно сохранение этой команды')
    require('note_refs' not in args or (name=='agent_handoff' and save and args.get('summary')), 'Explicit saved handoff required for authored references')
    root=g.root
    from .scope import authority
    if returning:
        require(authority(root) is None,'Use scoped agent_start without mode')
    if authority(root) is not None and name=='project_knowledge' and args.get('mode')=='annotations':
        require(not save,'Scoped annotation view is read only')
        from .knowledge_tools import lookup
        return json.dumps(lookup(root,args,g=g),ensure_ascii=False,indent=2)
    if authority(root) is not None and name!='project_health':
        require(not {'check_ids','check_commands'}.intersection(args),'Use pinned check declarations in scoped workflows')
        from .scope_workflow import dispatch as scoped_dispatch
        return scoped_dispatch(name,g,dict(args,**opts),save=save)
    before=metadata(root)
    try:
        profile=policy(root) if name!='project_health' else {}
    except (ValueError,TypeError,KeyError,OSError):
        # A malformed policy key may itself contain a private path. Local
        # explicit verify retains detailed diagnostics for the owner.
        raise ValueError('Workflow configuration invalid; run local verify for details') from None
    if returning:
        status=health(root)
        if status['status'] in ('invalid','unverified','not_indexed'):
            from .maintenance import report as maintenance_report
            raw={'continuation':{'task':task,'stage':'no_index' if status['status']=='not_indexed' else 'verification_required',
                                 'map':status['status'],'next_tool':'project_health',
                                 'action':'Verify or maintain map before relying on saved task evidence.'},
                 'maintenance':maintenance_report(root,status,exact=False)}
            return brief.render(root,name,dict(args,**opts,mode='return'),raw)
    if name in ('task_resume','change_context'):
        from .continuity import resume
        page=dict(offset=args.get('offset',0),limit=args.get('limit',25))
        result=resume(root,task,profile=profile,context_page=page if name=='change_context' else None,**page)
        if name=='change_context' and 'change_context' in result:
            result=dict(result['change_context'],task=result['task'],stage=result['stage'])
    elif name=='architecture_map':
        from .architecture import read
        result=read(g,args)
    elif name=='process_map':
        from .processes import read
        result=read(g,args)
    elif name=='behavior_map':
        from .behavior import read
        result=read(g,args)
    elif name in ('project_knowledge','entity_atlas','function_history'):
        from . import knowledge_tools as kt
        if name=='project_knowledge':
            result=kt.lookup(root,args,g=g)
        elif name=='entity_atlas':
            result=kt.entity(g,args)
        else:
            result=kt.history(g,args)
    elif name in ('project_memory','decision_history','migration_status'):
        result=memory.view(root,args,history=name=='decision_history',migrations=name=='migration_status')
    elif name in READ:
        result=({'health':status,'overview':{},'next_tools':['change_review'],'last_handoff':None}
                if returning else discover(root,profile,args,name))
        if name=='project_overview':
            from .architecture import overview
            from .knowledge_tools import require_graph
            try:
                require_graph(g)
                result['architecture']=overview(g.data.get('architecture'),'index')
            except (ValueError,OSError):
                from .following import preview
                try:result['architecture']=overview(preview(root).get('architecture'),'working')
                except (ValueError,OSError):result['architecture']=None
        if name in ('agent_start','project_health'):
            from .maintenance import report as maintenance_report
            result['maintenance']=maintenance_report(root,result.get('health') if name=='agent_start' else result,exact=returning)
        if name=='agent_start':
            result['handoff_bundle']={'command':'handoff-bundle --task <task-id>','publish_flag':'--publish','automatic_execution':False,
                                      'authored_refs':'CLI --save agent_handoff: use note_refs or [map:TASK:kind] lines in visible .md paths. Kinds goal, constraint, decision, last_result, next_effect.',
                                      'strict_transfer':'Use handoff-bundle --task ID --strict. Save task_prepare check_ids and check_commands before editing. After review and update, run-check --task ID --check FULL_ID. Imported register-check logs do not establish local execution. checkpoint-task saves observed progress; rerun-plan provides conservative dependency hints.',
                                      'decisions':'Saved record_lesson is a source reference/proposal, not acceptance. Use owner-authorized local memory decision workflow; never invent consent.'}
            from .continuity import resume
            edited=set()
            result['continuation']=resume(root,task,health=result['health'],short=True,profile=profile,scope=edited)
            result['overview']['architecture']=result['continuation'].get('architecture')
            if result['continuation']['stage']=='scope_review_required':
                result['health']['next']=result['continuation']['action']
                result['next_tools'].remove('change_review')
                result['next_tools'].insert(0,result['continuation']['next_tool'])
            if result['continuation']['stage']=='choose_task':result['last_handoff']=None
            paths={scope_path(root,p) for p in args.get('paths',[])}
            if not paths:
                paths.update(result['continuation'].get('plan',{}).get('requested',[]))
            paths.update(edited)
            relevant=match(profile,paths)
            result['required_rules']={k:r['text'] for k,r in relevant['rules'].items()
                                      if r['level']=='required'}
            result['open_incidents']=[k for k,r in relevant['incidents'].items() if r['status']=='open']
            result['workflow_configured']=bool(profile)
            result['memory']=memory.view(root,dict(paths=sorted(paths),limit=6),compact=True)
            result['next_tools'].extend(['task_resume','change_context','architecture_map','process_map','behavior_map','project_knowledge','entity_atlas','function_history','project_memory','decision_history','migration_status'])
            task=task or result['continuation']['task']
            if task:
                count=sum(1 for entry in worklog.proposals(root,task,visible_only=True)
                          if entry['data'].get('status')=='proposed')
                if count:
                    result['lesson_review']=dict(count=count, enforced=False, tool='known_incidents', task=task)
    elif name=='task_complete':
        result=worklog.completion(root,task)
    elif name=='agent_handoff' and not save and not args.get('summary'):
        handoff=worklog.last_handoff(root,task)
        worklog.require_visible_history(root,[handoff])
        result=dict(handoff=handoff)
    elif name in ('agent_handoff','record_lesson'):
        result=dict(paths=[scope_path(root,p) for p in args.get('paths',[])])
        require(words(args.get('summary')) and len(args['summary'])<=2000,'Нужен краткий summary')
        result['summary']=args['summary']
        if name=='record_lesson':
            document(root,args.get('source'))
            require(words(args.get('reason')),'Укажите основание предложения')
            result.update(status='proposed',source=args['source'],reason=args['reason'],enforced=False)
        else:
            require(words(args.get('next')) and len(args['next'])<=1200,'Укажите следующий шаг')
            result.update(next=args['next'],map_status=health(root)['status'])
            if save:
                from .transfer import collect
                result['note_refs']=collect(root,task,args)
            if task:
                review=worklog.latest(root,task,'review')
                if review:
                    progress=worklog.completion(root,task)
                    result.update(blockers=progress['blockers'],review_digest=progress['review_digest'])
    else:
        result=analysis(g,args,profile,name,save)
        if name=='known_incidents':
            del result['rules']
            result['memory']=memory.view(root,dict(paths=args.get('paths',[]),limit=10),incidents=True)
            if task:
                result['proposals']=[entry['data'] for entry in worklog.proposals(root,task)]
        if name=='applicable_rules':
            del result['incidents']
    require(metadata(root)==before,'Настройки изменились во время анализа')
    if save:
        dest=worklog.append(root,task,name,result)
        result=dict(result,saved=dest)
        if name=='change_review':
            result['review_digest']=worklog.digest(worklog.latest(root,task,'review'))
    if name=='change_review':
        from .maintenance import report as maintenance_report
        result['maintenance']=maintenance_report(root)
    if args.get('compact') and 'regression' in result:
        full=result['regression']
        result['regression']={k:full[k] for k in ('journey_order','check_order','missing_tests',
                              'warnings','without_test_witness','outside_profile','changes','symbols','behavior','processes')}
        result['regression']['manual_checks']=[k for k,c in full['checks'].items() if c['entrypoint']=='manual']
        result['regression']['tests']=list(full['tests'])
        result['compact']=True
    if name in ('applicable_rules','task_prepare'):
        from .knowledge_tools import lookup
        result['documented_invariants']=lookup(root,{'mode':'invariant','limit':5})
    result.update(tool=name,commands_executed=name=='function_history',release_authorized=False)
    if returning:
        return brief.render(root,name,dict(args,**opts,mode='return'),result)
    if opts:return brief.render(root,name,dict(args,**opts),result)
    if name in brief.ENABLED:return brief.wire(result)
    return json.dumps(result,ensure_ascii=False,indent=2)
