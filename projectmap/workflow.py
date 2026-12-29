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
    'process_map':('Действие через интерфейс, HTTP, проверки и изменения данных. Режимы maintain, migrate, evidence.',dict(SLICE,query=S,mode=S)),
    'behavior_map':('Режимы запуска, порядок обработчиков, явные условия отказа и ответы.',dict(SLICE,query=S,mode=S)),
    'project_knowledge':('Источники проекта, декларации, связи, решения, ограничения и инвентарь до построения графа.',dict(SLICE,query=S,mode=S)),
    'entity_atlas':('Сущность, обработчики, проверки прав, обращения к данным и статические связи тестов.',dict(SLICE,query=S,mode=S)),
    'function_history':('Коммиты, затрагивающие строки функции в текущей версии Git.',dict(query=S,limit=PAGING['limit'])),
    'project_memory':('Решения, требования и инциденты на дату, по файлам или задаче.',MEMORY_VIEW),
    'decision_history':('История одного решения с основаниями и авторами. Нужен subject.',PAGING),
    'migration_status':('Перенос требований, исходник, реализация и результаты по средам.',MEMORY_VIEW),
    'agent_start':('Как подключиться, что прочесть и проверить, с чего продолжить.', START),
    'project_overview':('Назначение, активная версия, точки входа и инструкции.',PATHS),
    'project_environment':('Языки, манифесты, наличие Git и тестов.',{}),
    'project_commands':('Команды и источники без выполнения.',{}),
    'project_health':('Актуальность индекса и профиля. Без автоматической индексации.',{}),
    'applicable_rules':('Принятые правила по путям, символам и изменениям.',SCOPE),
    'known_incidents':('Факты, причины и регрессии из истории этих компонентов.',SCOPE),
    'impact_analysis':('Влияние изменений по компонентам, маршрутам и данным двух графов.',SCOPE),
    'task_prepare':('Подготовка задачи, зависимости и обязательные проверки.',dict(SCOPE,compact={'type':'boolean'})),
    'change_review':('Сверка плана с изменениями до update.',dict(SCOPE,compact={'type':'boolean'})),
    'task_complete':('Проверить наличие доказательств, без допуска релиза.',{'task':S}),
    'record_lesson':('Подготовить предложение урока. Для записи требуется CLI --save.',dict(START,summary=S,source=S,reason=S)),
    'agent_handoff':('Прочитать или подготовить передачу задачи. Для записи требуется CLI --save.',dict(START,summary=S,next=S)),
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
    if not server.INSTRUCTIONS.startswith('Для нового'):
        server.INSTRUCTIONS='Для нового проекта начните с agent_start(max_tokens=768). Повторяйте с since=receipt только если помните ответ. Для подробностей уберите оба параметра. '+server.INSTRUCTIONS


def analysis(g,args,profile,name,save):
    root,task=g.root,args.get('task')
    planned=worklog.latest(root,task,'plan') if task and name=='change_review' else None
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
    if planned:
        selected['required'].update(base['required'])
        # Re-review must not silently discard a check saved on an earlier iteration.
        prior=worklog.latest(root,task,'review')
        if prior:
            require(prior['data']['plan_digest']==worklog.digest(planned),'Ревью относится к другому плану')
            selected['required'].update(prior['data']['required'])
        selected['outside_plan']=sorted(edits(report['changes'])-set(base['requested']))
    if name=='change_review':
        selected['change_context']=build(root,profile,report['changes'],basis='index',
                  planned=base['requested'] if planned else None,required=selected['required'])
    if save:
        require(name!='change_review' or planned,'Нужна запись task_prepare --save до начала работы')
        require(name!='task_prepare' or not worklog.latest(root,task,'plan'),'Для нового плана нужен новый ID')
        require(start==worklog.snapshot(root),'Файлы изменились во время анализа')
        selected['snapshot']=start
    return selected


def dispatch(name,g,args,*,save=False):
    require(not set(args)-set(TOOLS[name][1]),'Неизвестный параметр '+name)
    opts={k:args[k] for k in brief.OPTIONS if k in args}
    if opts:args={k:v for k,v in args.items() if k not in opts}
    task=args.get('task')
    if task is not None or save or name=='task_complete':
        worklog.identifier(task)
    require(not save or name in worklog.KINDS,'Недоступно сохранение этой команды')
    root=g.root
    before=metadata(root)
    profile=policy(root) if name!='project_health' else {}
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
            result=kt.lookup(root,args)
        elif name=='entity_atlas':
            result=kt.entity(g,args)
        else:
            result=kt.history(g,args)
    elif name in ('project_memory','decision_history','migration_status'):
        result=memory.view(root,args,history=name=='decision_history',migrations=name=='migration_status')
    elif name in READ:
        result=discover(root,profile,args,name)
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
        if name=='agent_start':
            from .continuity import resume
            edited=set()
            result['continuation']=resume(root,task,health=result['health'],short=True,profile=profile,scope=edited)
            result['overview']['architecture']=result['continuation'].get('architecture')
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
                home=worklog.folder(root,task)
                count=sum(1 for path in home.glob('*_proposal.json')
                          if worklog.read_entry(root,path)['data'].get('status')=='proposed')
                if count:
                    result['lesson_review']=dict(count=count, enforced=False, tool='known_incidents', task=task)
    elif name=='task_complete':
        result=worklog.completion(root,task)
    elif name=='agent_handoff' and not save and not args.get('summary'):
        result=dict(handoff=worklog.last_handoff(root,task))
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
                home=worklog.folder(root,task)
                result['proposals']=[worklog.read_entry(root,p)['data']
                                     for p in sorted(home.glob('*_proposal.json'))]
        if name=='applicable_rules':
            del result['incidents']
    require(metadata(root)==before,'Настройки изменились во время анализа')
    if save:
        dest=worklog.append(root,task,name,result)
        result=dict(result,saved=dest)
        if name=='change_review':
            result['review_digest']=worklog.digest(worklog.latest(root,task,'review'))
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
    if opts:return brief.render(root,name,dict(args,**opts),result)
    if name in brief.ENABLED:return brief.wire(result)
    return json.dumps(result,ensure_ascii=False,indent=2)
