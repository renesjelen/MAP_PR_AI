"""Static process evidence for FastAPI. No execution, no test credit, no release verdict."""
import ast
import json
import re
from collections import Counter, defaultdict, deque

from .behavior import name, rejects
from .process_web import collect, matches
from .knowledge_tools import page

DB = {'db','session','conn','connection','cur','cursor','raw','sa_conn'}
SQL = re.compile(r'^\s*(DELETE\s+FROM|UPDATE|INSERT\s+INTO|SELECT)\s+["\x60\[]?([A-Za-z_]\w*)\b',re.I)
# Deliberately only unqualified, simple single-table SELECT projections.
READ_TABLE = re.compile(r'^\s*SELECT\s+(?:\*|[A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s+FROM\s+([A-Za-z_]\w*)\s*(?=WHERE\b|ORDER\s+BY\b|LIMIT\b|;?\s*$)',re.I)
BEGIN = re.compile(r'^\s*BEGIN(?:\s+(?:DEFERRED|IMMEDIATE|EXCLUSIVE))?(?:\s+TRANSACTION)?\s*;?\s*$',re.I)
STEPS = {'add':'insert','add_all':'insert','delete':'delete','merge':'merge','get':'read',
         'query':'read','refresh':'read','commit':'commit','rollback':'rollback','flush':'flush'}
SKIP = (ast.ClassDef,ast.Lambda,ast.FunctionDef,ast.AsyncFunctionDef)


def calls_in(fn):
    pending=list(reversed(fn.body))
    while pending:
        n=pending.pop()
        if isinstance(n,SKIP):
            continue
        if isinstance(n,ast.Call):
            yield n
        pending.extend(reversed(list(ast.iter_child_nodes(n))))


def model(n):
    if isinstance(n,ast.Call):
        n=n.func
    first=name(n).split('.')[0]
    return first if first[:1].isupper() else None


def operation(call):
    function=name(call.func)
    receiver,_,method=function.rpartition('.')
    first=call.args[0] if call.args else None
    if function in ('shutil.rmtree','os.remove','os.unlink') or (receiver and method=='unlink'):
        return ('file_delete',function,None)
    if receiver.split('.')[-1] not in DB:
        return None
    if method in STEPS:
        return STEPS[method],function,model(first)
    if method not in ('execute','executemany','scalars','scalar','stream','stream_scalars'):
        return None
    expr=first
    while isinstance(expr,ast.Call) and isinstance(expr.func,ast.Attribute):
        if name(expr.func.value) in ('sa','sqlalchemy'):
            break
        expr=expr.func.value
    if isinstance(expr,ast.Call):
        verb=name(expr.func).split('.')[-1]
        if verb in ('select','insert','delete','update'):
            return ('read' if verb=='select' else verb,function,model(expr.args[0]) if expr.args else None)
        if verb=='text' and expr.args:
            expr=expr.args[0]
    if isinstance(expr,ast.Constant) and isinstance(expr.value,str):
        if BEGIN.fullmatch(expr.value):
            return 'begin',function,None
        if re.match(r'^\s*SELECT\b',expr.value,re.I):
            m=READ_TABLE.match(expr.value)
            # Do not name a table if later SQL contains a join, nested SELECT or UNION.
            if m and not re.search(r'\b(?:JOIN|SELECT|UNION|INTERSECT|EXCEPT|FROM)\b',expr.value[m.end():],re.I):
                return 'read',function,m[1]
            return 'read',function,None
        m=SQL.match(expr.value)
        if m:
            op=m[1].lower().split()[0]
            return ('read' if op=='select' else op,function,None if op=='select' else m[2])
    return 'sql_unknown',function,None


def representative(items, key):
    # Preserve rare operations such as a late commit or file removal in the preview.
    seen=set()
    for item in items:
        if key(item) not in seen:
            seen.add(key(item))
            yield item


def extract(root,graph,files,bodies,routes):
    nodes={n['id']:n for n in graph['nodes']}
    starts,gaps=collect(root,files,routes)
    outgoing=defaultdict(list)
    tests=defaultdict(list)
    weak=defaultdict(int)
    for edge in graph['edges']:
        a,b=edge['from'],edge['to']
        if edge['rel']=='calls' and b.startswith('sym:'):
            if edge.get('how') in ('local','import','module'):
                outgoing[a].append(edge)
            else:
                weak[a]+=1
        if edge['rel']=='covers' and edge.get('how')=='http' and a in nodes:
            tests[b].append(dict(path=nodes[a].get('path'),line=edge.get('line'),basis='http_test'))
    multiplicity=Counter(re.sub(r'\{[^}]+\}', '{}',r['endpoint']) for r in routes)
    cached={}

    def body(sid):
        if sid in cached:
            return cached[sid]
        p,_,func=sid[4:].partition('::')
        fn=bodies.get((p,func))
        if not fn or nodes.get(sid,{}).get('line') not in {fn.lineno, *(d.lineno for d in fn.decorator_list)}:
            return None
        found=[]
        points=set()
        aliases={}
        stores=Counter(n.id for n in ast.walk(fn) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store))
        for stmt in ast.walk(fn):
            if isinstance(stmt,ast.Assign) and len(stmt.targets)==1 and isinstance(stmt.targets[0],ast.Name):
                var=stmt.targets[0].id
                if stores[var]!=1 or not isinstance(stmt.value,ast.Call):
                    continue
                constructor=stmt.value
                if name(constructor.func).endswith('.get') and constructor.args:
                    aliases[var]=(stmt.lineno,model(constructor.args[0]))
                elif model(constructor):
                    aliases[var]=(stmt.lineno,model(constructor))
        for call in calls_in(fn):
            points.add((call.lineno,name(call.func).split('.')[-1]))
            effect=operation(call)
            if effect:
                kind,op,target=effect
                if kind in ('insert','delete','read') and not target and call.args:
                    line,alias=aliases.get(name(call.args[0]),(0,None))
                    if line<call.lineno:target=alias
                found.append(dict(kind=kind,call=op,target=target,path=p,line=call.lineno,
                                  function=func,basis='call_pattern',inferred=True))
        children=[]
        for edge in sorted(outgoing[sid],key=lambda e:(e.get('line',0),e['to'])):
            child=edge['to'].partition('::')[2]
            if (edge.get('line'),child) in points:
                children.append((edge['to'],dict(path=p,line=edge['line'],function=func,
                                                  callee=child,basis=edge['how'])))
        cached[sid]=found,children,list(rejects(fn))
        return cached[sid]

    result={}
    for route in routes:
        rid=route['id']
        sid='sym:'+route['path']+'::'+route['handler']
        entries=starts.get(rid,[])
        for event in entries:
            if event.get('control'):
                element=nodes.get('ui:'+event['path']+'#'+event['control'])
                if element:
                    event['control_line']=element['line']
        effects=[]
        denied=[]
        if route.get('local_declaration'):
            # No resolver symbol for this closure. Never borrow calls/tests of a namesake.
            local=bodies[(route['path'],route['handler'],route['line'])]
            sid='local:'+rid
            cached[sid]=([dict(kind=e[0],call=e[1],target=e[2],path=route['path'],line=c.lineno,
                               function=local.name,basis='call_pattern',inferred=True)
                          for c in calls_in(local) if (e:=operation(c))],[],[])
        queue=deque([(sid,[])])
        visited=set()
        skipped=0
        while queue and len(visited)<40:
            current,chain=queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            data=body(current)
            if data is None:
                skipped+=1
                continue
            actions,children,failures=data
            effects.extend(dict(a,via=chain) for a in actions)
            if len(chain)==1:
                denied.extend(dict(f,path=current[4:].partition('::')[0],via=chain) for f in failures)
            skipped+=weak[current]
            if len(chain)<2:
                queue.extend((child,chain+[step]) for child,step in children)
            else:
                skipped+=len(children)
        labels=[]
        if route.get('local_declaration'):labels.append('local_declaration')
        if not entries: labels.append('no_ui_source')
        elif not any(e.get('control_line') or e['via']=='anchor' for e in entries):
            labels.append('no_control_binding')
        if (multiplicity[re.sub(r'\{[^}]+\}', '{}',route['endpoint'])]>1 or
                any(e['candidates']>1 for e in entries) or route['ambiguous_test_sites']):
            labels.append('ambiguous_target')
        if not effects: labels.append('no_effect_found')
        if skipped or queue: labels.append('partial_call_graph')
        if len(entries)>64 or len(effects)>240 or len(denied)>30: labels.append('evidence_limit')
        if any(x['kind']=='sql_unknown' for x in effects):labels.append('unknown_sql')
        if not tests[sid]: labels.append('no_unique_http_test')
        result[rid]=dict(endpoint=route['endpoint'],entries=entries[:64],effects=effects[:240],helper_failures=denied[:30],
                         tests=tests[sid][:64],gaps=labels,registration=nodes[rid]['contract'].get('order',[]))
        if len(tests[sid])>64 and 'evidence_limit' not in labels:labels.append('evidence_limit')
    return dict(schema=1,by_route=result,partial_web_files=gaps,project_executed=False)


def brief(route,data):
    r=dict(route)
    r['registration']=data['registration']
    r['gaps']=data['gaps']
    r['entries']=sorted(data['entries'],key=lambda x:('event' not in x,'control' not in x))[:3]
    r['tests']=data['tests'][:3]
    r['helper_failures']=data['helper_failures'][:3]
    r['effects']=example_effects(data)
    r['counts']={k:len(data[k]) for k in ('entries','tests','effects','helper_failures')}
    return r


def select(graph,query):
    data=graph.get('processes',{}).get('by_route',{})
    method,_,path=query.partition(' ')
    for route in graph.get('behavior',{}).get('routes',[]):
        row=data.get(route['id'])
        if row is None:continue
        if path.startswith('/'):
            verb,_,pattern=route['endpoint'].partition(' ')
            if verb!=method.upper() or not matches(pattern,path.partition('?')[0]):continue
        elif query and query.casefold() not in json.dumps([route,row],ensure_ascii=False).casefold():
            continue
        yield route,row


def read(g,args):
    if args.get("mode")=="dataflow":
        from .data_flow import read as flow
        return flow(g,args)
    from .knowledge_tools import require_graph
    try:
        require_graph(g)
        graph,source=g.data,'index'
    except ValueError:
        from .following import preview
        graph,source=preview(g.root),'working'
    if 'processes' not in graph:
        raise ValueError('Для маршрутов действий нужна карта 0.14.0 или новее')
    mode=args.get('mode','maintain')
    if mode not in ('maintain','migrate','evidence'):
        raise ValueError('Режимы process_map — maintain, migrate, evidence')
    query=args.get('query','').strip()
    pairs=list(select(graph,query))
    rows=[]
    for route,row in pairs:
        if mode=='evidence':
            for field in ('entries','helper_failures','effects','tests'):
                rows.extend(dict(route=route['id'],section=field,**ev) for ev in row[field])
        else:
            item=brief(route,row)
            if mode=='migrate':
                item['compare']=['dispatch','status','media_type','body','denied_without_changes']
                item['compare']+=sorted(set(e['kind'] for e in row['effects']))
                item['input']=query if re.fullmatch(r'[A-Za-z]+ /[\w./{}-]*',query) else route['endpoint']
            rows.append(item)
    web=graph['processes']['partial_web_files']
    return dict(page(rows,dict({'limit':10 if mode=='evidence' else 2},**args)),
                mode=mode,source=source,routes=len(pairs),partial_web_files=web[:8],
                partial_web_count=len(web),runtime_verified=False,tests_executed=False,
                limitation='Статические кандидаты. JS по методу и пути, прямые вызовы Python до двух переходов. Условия и выполнение проверить отдельно.',
                next_step={'maintain':'Сверьте вход, общие операции и отказы. Подробности в mode=evidence.',
                           'migrate':'На одноразовых данных сравните обе реализации и состояние после отказа.',
                           'evidence':'via указывает на вызовы в исходниках. Порядок выдачи не является трассой.'}[mode])


def example_effects(row):
    # Prioritize the first example of each operation, then examples from other helpers.
    effects=row['effects']
    def priority(e):
        if e['target'] and e['target'].casefold() in row['endpoint'].lower().split('/'):
            return 0
        return 1 if e['kind']=='delete' and e['call'].endswith('.execute') and e['target'] and e['target'].islower() else 2
    chosen=list(representative(sorted(effects,key=priority),lambda e:e['kind']))
    for e in representative(effects,lambda e:(e['kind'],e['function'])):
        if e not in chosen and len(chosen)<10:
            chosen.append(e)
    return chosen


NOTES={'local_declaration':'локальный обработчик, внешние вызовы не раскрыты','no_control_binding':'элемент интерфейса не установлен','no_ui_source':'вход из интерфейса не найден','ambiguous_target':'возможны разные обработчики',
       'no_effect_found':'операции не распознаны','partial_call_graph':'часть вызовов не раскрыта',
       'unknown_sql':'есть неразобранный SQL','no_unique_http_test':'нет однозначной связи с HTTP-тестом',
       'evidence_limit':'достигнут лимит примеров'}
KINDS={'begin':'BEGIN','read':'чтение','delete':'удаление','file_delete':'удаление файлов','insert':'добавление',
       'update':'изменение','merge':'слияние','rollback':'откат','commit':'фиксация','flush':'flush',
       'sql_unknown':'вид SQL не определён'}


def lines(row):
    """Single compact projection for HTML and Markdown. Reference only indexed files."""
    if not row:
        return []
    def point(item,label):
        return dict(path=item['path'],line=item['line'],label=label)
    items=[]
    for e in sorted(row['entries'],key=lambda x:('event' not in x,'control' not in x))[:3]:
        source=('#'+e['control']+' ' if 'control' in e else '')
        if e.get('control_line'):source+='L'+str(e['control_line'])+' '
        if e.get('event'):source+=e['event']+' L'+str(e['event_line'])+' → '
        items.append(point(e,'Возможный вход · '+source+e['via']))
    for f in row['helper_failures'][:3]:
        items.append(point(f,'HTTP '+str(f['status'])+' · '+f['via'][0]['callee']+' · '+f['condition']))
    for e in example_effects(row):
        via=' → '.join(s['callee'] for s in e['via'])
        label=' · '.join(v for v in (KINDS[e['kind']],via,e['call'],e.get('target')) if v)
        items.append(point(e,label))
    for e in row['tests'][:2]:
        items.append(point(e,'Связанный HTTP-тест · запуск не подтверждён'))
    if row['gaps']:
        items.append(dict(label='Ограничения · '+', '.join(NOTES[k] for k in row['gaps'])))
    return items


def affected(graph, paths):
    """Look up UI, helper and test sources in addition to the route file."""
    for route,row in select(graph,''):
        refs={route['path']}
        for k in ('entries','effects','tests','registration','helper_failures'):
            for step in row[k]:
                refs.add(step['host'] if k=='registration' else step['path'])
                if k in ('effects','helper_failures'):
                    refs.update(v['path'] for v in step['via'])
        for denial in route['failures']:
            if denial.get('helper'):refs.add(denial['helper']['path'])
        if refs.intersection(paths):
            yield route, row, sorted(refs.intersection(paths))


def _positions(row):
    # Source lines can move with no change to dispatch.
    return sorted((step['host'],step['app'],step['position'],step['total'])
                  for step in row['registration'])


def _patterns(row):
    return [(e['kind'],e['function'],e['call'],e['target'] or '') for e in row['effects']]


def _difference(previous,current):
    """Only compare extracted declarations. Never infer execution order from a call graph."""
    from .behavior import facts
    if not previous or not current:
        return ['declaration_added' if current else 'declaration_removed']
    (left,a,_),(right,b,_)=previous,current
    changes=[]
    if _positions(a)!=_positions(b):
        changes.append('registration_order')
    if facts(left)!=facts(right):
        changes.append('contract')
    if sorted(_patterns(a))!=sorted(_patterns(b)):
        changes.append('operations')
    def denials(data):
        return sorted((r['path'],r['condition'],r['status']) for r in data['helper_failures'])
    if denials(a)!=denials(b):
        changes.append('helper_failures')
    return changes


def review(before,after,paths,*,changed=None):
    if changed is None:changed=paths
    comparable=all(g.get('processes',{}).get('schema')==1 and g.get('behavior',{}).get('schema')==1
                   for g in (before,after))
    def snapshot(graph):
        # A duplicate route's graph ID includes a line number. Pair declarations by
        # identity instead and retain both snapshots even when a link disappeared.
        hits={r['id']:p for r,_,p in affected(graph,paths)}
        copies=Counter()
        result={}
        for route,row in select(graph,''):
            identity=(route['endpoint'],route['path'],route['handler'])
            copies[identity]+=1
            result[identity+(copies[identity],)]=(route,row,hits.get(route['id'],[]))
        return result
    old,new=snapshot(before),snapshot(after)
    keys={k for side in (old,new) for k,v in side.items() if v[2]}
    unparsed=set().union(*(g.get('behavior',{}).get('unparsed',[]) for g in (before,after)))
    rows=[]
    for key in sorted(keys):
        previous,current=old.get(key),new.get(key)
        route,data,refs=current or previous
        files=set(refs)|set(previous[2] if previous else [])
        a=set(_patterns(previous[1])) if previous else set()
        b=set(_patterns(current[1])) if current else set()
        failures=sorted((files|{route['path']}) & unparsed)
        usable=comparable and not failures
        diff=_difference(previous,current) if usable else []
        row=dict(endpoint=route['endpoint'],handler=route['handler'],path=route['path'],
                 files=sorted(files)[:5],unparsed=failures[:5],edited=sorted(files & changed)[:5],
                 match='static_change' if diff else 'file_candidate',differences=diff,
                 linked_before=bool(previous and previous[2]),linked_now=bool(current and current[2]),
                 added_patterns=sorted(b-a)[:6] if usable else [],lost_patterns=sorted(a-b)[:6] if usable else [],
                 check=sorted({e[0] for e in a|b}),http_tests=len(data['tests']))
        if 'registration_order' in diff:
            row['order']={k:x[1]['registration'][:6] for k,x in [('before',previous),('after',current)]}
        rows.append(row)
    rows.sort(key=lambda x:(not x['differences'],not x['edited']))
    count=sum(bool(r['differences']) for r in rows)
    return dict(total=len(rows),static_changes=count,file_candidates=len(rows)-count,
                items=rows[:12],truncated=len(rows)>12,baseline_available=comparable,
                tests_executed=False,runtime_verified=False,
                note='Изменения видны в разобранных объявлениях. Остальные кандидаты связаны по файлам. Сверьте через process_map и проверьте выполнение.')
