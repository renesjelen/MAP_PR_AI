"""Stateless, bounded projections of read-only tools. The unabridged result remains authoritative."""
import hashlib
import json
import re
from .budget import counter
from .release import require

ENABLED=('agent_start','task_resume','change_context','process_map')
LEAN=frozenset(ENABLED+('task_context','context_many','get_symbol_source','explore','trace_flow','detect_changes',
                        'project_health','project_commands','task_prepare'))
OPTIONS={'max_tokens':dict(type='integer',minimum=384,maximum=8192),
         'since':dict(type='string',minLength=1,maxLength=600)}
GROUPS=('checks','edits','decisions','action','plan','handoff','tasks','guides','rules','commands',
        'routes','entries','failures','operations','evidence','project','tests','behavior')


def wire(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def stamp(value):
    raw=json.dumps(value,ensure_ascii=False,separators=(',',':'),sort_keys=True)
    return hashlib.sha256(raw.encode('utf8')).hexdigest()[:20]


def pick(row,*keys):
    return {k:row[k] for k in keys if k in row and row[k] is not None}


def session(raw):
    s=raw.get('continuation',raw)
    c=s.get('change_context',s if 'pending' in s else {})
    review=s.get('review',{})
    state=dict(pick(s,'task','stage','map','next_tool','baseline_available','available_tasks'),
               **pick(c,'basis','pending','available'))
    if c.get('scope_review'):state['scope_review']=c['scope_review']
    if raw.get('maintenance'):
        m=raw['maintenance'];state['maintenance']={'structure':m['structure'],'enrichment':m['enrichment']['state'],'next':m.get('next')}
        if m.get('parsing'):
            state['maintenance']['parsing']=m['parsing']['status']
            if m['parsing'].get('grammar_errors'):state['maintenance']['grammar_errors']=m['parsing']['grammar_errors']
    if 'stage' in s and s['stage']=='choose_task':
        state['choose_task']=True
    if review:
        state['blockers']=len(review['blockers'])
        state['review']=review['result']
    if 'working' in s:state['working']=s['working']['status']
    groups={}
    for key in ('checks','edits','outside_plan','reminders'):
        page=c.get(key)
        if page is not None:
            state[key]=page['total']
            if page.get('next_offset') is not None:
                state.setdefault('next_offset',{})[key]=page['next_offset']
    groups['checks']=[pick(r,'id','status','kind','title','required') for r in c.get('checks',{}).get('items',[])]
    if not groups['checks'] and review.get('checks'):
        groups['checks']=[dict(id=k,status=v) for k,v in review['checks'].items()]
    outside=(c.get('outside_plan') or {}).get('items',[])
    groups['edits']=[dict(path=p,outside_plan=True) for p in outside]
    groups['edits']+=[dict(path=p) for p in c.get('edits',{}).get('items',[]) if p not in outside]
    groups['decisions']=[pick(r,'kind','id','origin','summary','source','source_current','matched',
                              'reference_lines','status','enforced','checks','regression','gaps')
                         for r in c.get('reminders',{}).get('items',[])]
    if 'action' in s:groups['action']=[s['action']]
    if s.get('plan'):groups['plan']=[pick(s['plan'],'requested','queries')]
    if s.get('handoff'):groups['handoff']=[pick(s['handoff'],'advisory','summary','next','at')]
    if s.get('transfer_index'):
        transfer=s['transfer_index']
        state['missing_references']=transfer['missing_references']
        state['historic_refs']=transfer['historic']
        cutoff=transfer.get('checkpoint_cutoff')
        if cutoff:
            state['checkpoint_cutoff']=pick(cutoff,'status','reasons','next_tool','observed_event_count')
        groups.setdefault('handoff',[]).extend(
            pick(r,'kind','path','line','currentness') for r in transfer['references'])
    groups['tasks']=s.get('tasks',[]) if s.get('stage')=='choose_task' else []
    groups['behavior']=review.get('behavior',[])
    overview=raw.get('overview',{})
    if overview:
        if 'declared_release' in overview:state['release']=overview['declared_release']
        groups['guides']=overview.get('read_first',[])
        groups['rules']=[dict(id=k,text=v) for k,v in raw.get('required_rules',{}).items()]
        groups['project']=[pick(overview,'name','purpose','entrypoints','entrypoint_candidates')]
        groups['commands']=[pick(item,'command','source','cwd','kind','verified') for item in raw.get('commands',[])]
    return state,groups


def process(raw):
    state=pick(raw,'mode','source','routes','total','next_offset','offset','partial_web_count')
    state.update(runtime_verified=False,tests_executed=False,static_only=True)
    if raw['mode'] in ('evidence','dataflow'):
        if raw['mode']=='dataflow':
            state.update(pick(raw,'field','endpoint','graph_revision','partial','effects','gaps','bounds'))
        return state,{'evidence':raw['items']}
    groups={k:[] for k in ('routes','entries','failures','operations','tests')}
    for i,r in enumerate(raw['items']):
        groups['routes'].append(dict(ref=i,**pick(r,'endpoint','path','handler','line','status','guards',
                     'registration','response_class','response_model','ambiguous_test_sites','gaps','counts','compare')))
        for key in ('entries','failures','helper_failures','effects','tests'):
            dest={'helper_failures':'failures','effects':'operations'}.get(key,key)
            for x in r.get(key,[]):
                row=pick(x,'path','line','function','kind','call','target','status','condition','raise_line',
                         'helper','control','event','event_line','binding_line','control_line','candidates','inferred','via')
                if key=='effects':
                    row.pop('via',None)
                groups[dest].append(dict(ref=i,**row))
    return state,groups


def render(root,name,args,raw):
    """The client echoes a receipt only while retaining its previous projection.
    No session state, file contents or history is saved by this function.
    """
    budget=args.get('max_tokens',768)
    require(type(budget) is int and 384<=budget<=8192,'max_tokens должен быть от 384 до 8192')
    count=counter(root)
    unit='bytes' if count('abc')==3 else 'o200k_base'
    prior=args.get('since','')
    require(isinstance(prior,str) and len(prior)<=600,'Некорректная отметка since')
    query={k:v for k,v in args.items() if k not in OPTIONS}
    scope=stamp([1,str(root.resolve()),name,query,budget,unit])
    state,blocks=process(raw) if name=='process_map' else session(raw)
    if name=='agent_start' and args.get('mode')=='return':
        maintenance=state.get('maintenance',{})
        enrichment=raw.get('maintenance',{}).get('enrichment',{})
        layers=enrichment.get('layers',{})
        if maintenance.get('structure')=='current' and layers:
            maintenance['layers']={k:pick(v,'verified','eligible','pending') for k,v in layers.items()}
            maintenance['model_revision_verified']=enrichment.get('model_revision_verified',False)
            complete=(enrichment.get('state')=='annotation_fingerprints_match'
                      and all(v.get('pending')==0 and v.get('verified')==v.get('eligible')
                              for v in layers.values()))
            maintenance['enrich_action']='skip' if complete else 'check_worker_before_resume'
        # Keep safety rules and task evidence ahead of onboarding material.
        blocks={k:blocks[k] for k in ('tasks','action','handoff','plan','checks','edits',
                'outside_plan','decisions','behavior','rules') if blocks.get(k)}
    # A different selected task must get a fresh view even if the request omitted its ID.
    scope=stamp([scope,state.get('task'),state.get('stage')=='choose_task'])
    source=stamp([scope,raw])
    parts={k:v for k,v in blocks.items() if v}
    prefix=scope+'.'+source
    known={}
    if re.fullmatch(r'[0-9a-f]{20}\.[0-9a-f]{20}(?:\.[A-Z][0-9a-f]{20})*',prior) and prior.startswith(scope+'.'):
        known={x[0]:x[1:] for x in prior.split('.')[2:]}
    def code(k):return chr(65+GROUPS.index(k))
    # Fit the route identifiers before their details. Never cut a row
    # or attach a detail to a route whose identity did not fit.
    base=dict(tool=name,view='brief',unit=unit,release_authorized=False,partial=True,state=state)
    visible={}
    def packet():
        receipt=prefix+''.join('.'+code(k)+stamp(v) for k,v in visible.items())
        missing={k:len(v)-len(visible.get(k,[])) for k,v in parts.items() if len(v)>len(visible.get(k,[]))}
        return dict(base,receipt=receipt,omitted=missing,sections=visible)
    if count(wire(packet()))>budget:
        # Oversized identifiers or very small byte budgets must fail visibly.
        return wire(dict(tool=name,view='details_required',partial=True,unit=unit,
                         release_authorized=False,**pick(state,'pending','stage','next_tool','outside_plan','scope_review','runtime_verified')))
    stopped=set()
    schedule=[('routes',i) for i in range(min(len(parts.get('routes',[])),25))]
    schedule.extend((k,i) for i in range(min(25,max(map(len,parts.values()),default=0)))
                    for k,v in parts.items() if k!='routes' and i<len(v))
    for k,i in schedule:
        rows=parts[k]
        if k in stopped:continue
        if name=='process_map' and k not in ('routes','evidence') and rows[i]['ref']>=len(visible.get('routes',[])):
            stopped.add(k)
            continue
        visible.setdefault(k,[]).append(rows[i])
        if count(wire(packet()))>budget:
            visible[k].pop()
            if not visible[k]:del visible[k]
            stopped.add(k)
    full=packet()
    if prior==full['receipt']:
        if name=='agent_start' and args.get('mode')=='return':
            return wire(dict(tool=name,view='unchanged',reuse_receipt=True,sections={},
                             partial=True,unit=unit,release_authorized=False))
        result=dict(full,view='unchanged',sections={},reuse_receipt=True)
        del result['receipt']
    elif known:
        kept={k:v for k,v in visible.items() if known.get(code(k))!=stamp(v)}
        removed=[k for k in GROUPS if code(k) in known and k not in visible]
        result=dict(full,view='delta',sections=kept,removed=removed)
    else:
        result=full
    encoded=wire(result)
    return encoded if count(encoded)<=budget else wire(full)


def measure(root,task=None,limit=768):
    """Measure actual MCP result text and request arguments, without a model or writes."""
    from .portable import configure
    from .config import load_config
    from .freshness import local
    from .mcp_server import Graph,PROTOCOL_META,PROTOCOL,CAPS_META
    require(type(limit) is int and 384<=limit<=8192,'max_tokens должен быть от 384 до 8192')
    server=configure(root,None)
    graph=Graph(root,local(root,load_config(root).graph),lazy=True)
    count=counter(root)
    rows=[]
    def invoke(tool,**extra):
        args={'task':task} if task else {}
        args.update(extra)
        params=dict(name=tool,arguments=args,_meta={PROTOCOL_META:PROTOCOL,CAPS_META:{}})
        reply=server.handle(dict(id=len(rows)+1,jsonrpc='2.0',method='tools/call',params=params),graph)
        out=reply.get('result',{})
        require(out.get('isError') is False,'Не удалось измерить '+tool)
        text=out['content'][0]['text']
        value=json.loads(text)
        rows.append(dict(tool=tool,view=value.get('view','full'),arguments=count(wire(args)),text=count(text)))
        return value
    start=invoke('agent_start')
    invoke('task_resume')
    invoke('change_context')
    first=invoke('agent_start',max_tokens=limit)
    again=invoke('agent_start',max_tokens=limit,since=first['receipt']) if 'receipt' in first else None
    full=start.get('continuation',{})
    state=first.get('state',{})
    agree=all(state.get(k)==full.get(k) for k in ('stage','task','map'))
    change=full.get('change_context',{})
    expected=change.get('checks',{}).get('total',0)
    shown=len(first.get('sections',{}).get('checks',[]))
    return dict(unit='bytes' if count('abc')==3 else 'o200k_base',budget=limit,
                requests=rows,three_full_text=sum(r['text'] for r in rows[:3]),
                tools_schema=count(wire(server.tool_schemas())),
                lean_schema=count(wire([s for s in server.tool_schemas() if s['name'] in LEAN])),
                repeat_unchanged=bool(again and again['view']=='unchanged'),
                same_task_stage_map_pending=agree and state.get('pending')==change.get('pending'),
                checks_total=expected,checks_shown=shown,omitted=first.get('omitted'),
                model_called=False,release_authorized=False,
                note='Размер текста и аргументов. Стоимость, полная сессия модели и эквивалентность ответов не измеряются.')
