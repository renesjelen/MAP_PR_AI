"""Read a local MAP_PR_AI Python graph. Collect static evidence without importing the project.
The report is advisory. Local literals only, no evaluation of application code.
"""
from pathlib import Path
import ast, hashlib, json, re
from .graphbuf import read_text
from .paths import is_test_path
from .knowledge import clean
from collections import defaultdict, Counter

def name(x):
    if isinstance(x,ast.Name):return x.id
    if isinstance(x,ast.Attribute):return name(x.value)+'.'+x.attr
    return ''

def literal(n):
    if isinstance(n,ast.Constant) and isinstance(n.value,(str,int)):return n.value

def arg(call,k):
    return next((v.value for v in call.keywords if v.arg==k),None)

def display(n):
    if n is None:return None
    if isinstance(n,ast.Constant):return str(n.value) if type(n.value)==int else '<dynamic>'
    return name(n) or '<dynamic>'

def key(url):
    return re.sub(r'\{[A-Za-z_]\w*\}','{}',url)

def modes(tree,p):
    """Describe literal choices for an argparse mode in a guarded entry point."""
    guarded=[s for s in tree.body if isinstance(s,ast.If) and isinstance(s.test,ast.Compare)
             and isinstance(s.test.left,ast.Name) and s.test.left.id=='__name__'
             and len(s.test.ops)==1 and isinstance(s.test.ops[0],ast.Eq)
             and literal(s.test.comparators[0])=='__main__']
    if not guarded:return []
    called={name(c.func) for s in guarded for stmt in s.body for c in ast.walk(stmt) if isinstance(c,ast.Call)}
    parts=p[:-3].split('/')
    if parts[-1]=='__main__':parts.pop()
    if not parts or not all(v.isidentifier() for v in parts):return []
    result=[]
    for fn in tree.body:
        if not isinstance(fn,ast.FunctionDef) or fn.name not in called:continue
        for c in ast.walk(fn):
            if not isinstance(c,ast.Call) or not name(c.func).endswith('.add_argument') or not c.args:continue
            if literal(c.args[0])!='mode':continue
            choices=arg(c,'choices')
            if not isinstance(choices,(ast.Tuple,ast.List)):continue
            for elt in choices.elts:
                choice=literal(elt)
                if not isinstance(choice,str) or not re.fullmatch('[a-zA-Z0-9_-]+',choice):continue
                result.append(dict(command='python -m '+'.'.join(parts)+' '+choice,mode=choice,
                    default=literal(arg(c,'default'))==choice,path=p,line=c.lineno,verified=False))
    return result

def includes(tree,src,paths):
    """Only unconditional top-level includes with a statically identifiable import."""
    modules={}
    apps=set()
    calls=[]
    for n in tree.body:
        if isinstance(n,ast.ImportFrom) and n.module and n.level==0:
            for a in n.names:
                mod=n.module.replace('.','/')
                local=a.asname or a.name
                if mod+'/'+a.name+'.py' in paths:
                    modules[local+'.router']=mod+'/'+a.name+'.py'
                elif a.name=='router' and mod+'.py' in paths:
                    modules[local]=mod+'.py'
        if isinstance(n,ast.Import):
            for a in n.names:
                mod=a.name.replace('.','/')+'.py'
                if mod in paths:modules[(a.asname or a.name)+'.router']=mod
        if isinstance(n,ast.Assign) and isinstance(n.value,ast.Call) and name(n.value.func).split('.')[-1]=='FastAPI':
            apps.update(name(x) for x in n.targets if isinstance(x,ast.Name))
        if not isinstance(n,ast.Expr) or not isinstance(n.value,ast.Call):continue
        c=n.value
        if not isinstance(c.func,ast.Attribute) or c.func.attr!='include_router' or not c.args:continue
        module=modules.get(name(c.args[0]))
        owner=name(c.func.value)
        if not module or owner not in apps or c.keywords or len(c.args)!=1:continue
        calls.append(dict(host=src,app=owner,router=module,line=c.lineno))
    return calls

def printable(node,text):
    if len(text)>180 or re.search(r'token|secret|password|credential|api_?key|passwd|authorization',text,re.I):
        return False
    return all(not isinstance(v,ast.Constant) or not isinstance(v.value,(bytes,str)) or
               (isinstance(v.value,str) and re.fullmatch(r"[a-zA-Z0-9._ -]{0,20}",v.value))
               for v in ast.walk(node))

def rejects(fn):
    pending=list(fn.body)
    while pending:
        cond=pending.pop(0)
        if isinstance(cond,(ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda,ast.ClassDef)):continue
        pending.extend(ast.iter_child_nodes(cond))
        if not isinstance(cond,ast.If) or not cond.body:continue
        stmt=cond.body[0]
        if not isinstance(stmt,ast.Raise) or not isinstance(stmt.exc,ast.Call):continue
        if name(stmt.exc.func).split('.')[-1]!='HTTPException':continue
        v=arg(stmt.exc,'status_code') or (stmt.exc.args[0] if stmt.exc.args else None)
        code=re.search(r'(?:^|HTTP_)([45]\d\d)(?:_|$)',display(v) or '')
        if not code:continue
        # The direct test and the helper name are source evidence, never executed.
        try:test=ast.unparse(cond.test)
        except RecursionError:continue
        if not printable(cond.test,test):test="<inspect source>"
        yield dict(condition=test,status=int(code[1]),line=cond.lineno,raise_line=stmt.lineno)

def extract(root,graph):
    nodes={n['id']:n for n in graph['nodes']}
    files={n['path']:n for n in nodes.values() if n['kind']=='file'}
    routes=[n for n in nodes.values() if n['kind']=='route']
    hosts=[]; starts=[]; bodies={}; warnings=[]
    calls=defaultdict(list)
    for e in graph['edges']:
        if e['rel']=='calls' and e.get('how') in ('local','import','module','self','class'):
            calls[e['from']].append(e['to'])
    for p,n in files.items():
        if not p.endswith(".py") or is_test_path(p):continue
        src=root/p
        if not src.resolve().is_relative_to(root) or src.resolve()!=src:raise ValueError('unsafe path')
        data=read_text(root,p)
        if data is None:continue
        if n.get("text_sha256") and hashlib.sha256(data.encode("utf8")).hexdigest()!=n["text_sha256"]:
            raise ValueError("Исходники изменились во время анализа")
        try:tree=ast.parse(data)
        except (UnicodeError,SyntaxError,RecursionError,ValueError):
            warnings.append(p)
            continue
        starts.extend(modes(tree,p))
        hosts.extend(includes(tree,p,files))
        for fn in tree.body:
            if isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)):
                bodies[(p,fn.name)]=fn
        # A factory may declare several handlers with the same name. Index by location.
        for fn in ast.walk(tree):
            if isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)) and fn.decorator_list:
                bodies[(p,fn.name,fn.lineno)]=fn
    groups=defaultdict(list)
    contracts=[]
    for n in routes:
        p=n.get('path','')
        fn=bodies.get((p,n.get('handler'),n.get('line')))
        if not fn or not n.get("sub"):continue
        local=bodies.get((p,fn.name)) is not fn
        deco=next((x for x in fn.decorator_list if isinstance(x,ast.Call)
                   and isinstance(x.func,ast.Attribute) and x.func.attr.upper()==n['sub']
                   and x.args and isinstance(literal(x.args[0]),str) and n['label'].endswith(literal(x.args[0]))),None)
        if not deco:continue
        sid=None if local else 'sym:'+p+'::'+fn.name
        errors=list(rejects(fn))
        for rejection in errors:
            for target in calls[sid]:
                path,func=target[4:].split('::',1)
                if not re.fullmatch(r'(?:not )?'+re.escape(func)+r'\([^\n]*\)',rejection['condition']):continue
                helper=bodies.get((path,func))
                if not helper or len(helper.body)!=1 or not isinstance(helper.body[0],ast.Return):continue
                try:expr=ast.unparse(helper.body[0].value)
                except RecursionError:continue
                if not printable(helper.body[0].value,expr):continue
                rejection['helper']=dict(path=path,line=helper.body[0].lineno,expression=expr)
        record=dict(id=n['id'],endpoint=n['label'],path=p,line=fn.lineno,decorator=deco.lineno,handler=fn.name,
                    response_class=display(arg(deco,'response_class')),response_model=display(arg(deco,'response_model')),
                    status=display(arg(deco,'status_code')),guards=n.get('guards',''),failures=errors,
                    ambiguous_test_sites=len(n.get('http_test_candidates',[])))
        if local:
            record['local_declaration']=True
        n['contract']={k:record[k] for k in ('response_class','response_model','status','failures','decorator')}
        contracts.append(record)
        if not local and name(deco.func.value)=='router':
            for h in hosts:
                if h['router']==p:
                    group=(h['host'],h['app'],key(n['label']))
                    groups[group].append(dict(order_line=h['line'],**record))
    collisions=[]
    for (host,app,k),entries in sorted(groups.items()):
        if len(entries)<2:continue
        entries.sort(key=lambda x:(x['order_line'],x['line']))
        for i,row in enumerate(entries):
            nodes[row['id']]['contract'].setdefault('order',[]).append(
                dict(host=host,app=app,line=row['order_line'],position=i+1,total=len(entries)))
        collisions.append(dict(host=host,app=app,key=k,candidates=entries,
            interpretation='Static ordering of matching direct includes only. Check actual dispatch in the running application.'))
    from .processes import extract as extract_processes
    graph['processes']=extract_processes(root,graph,files,bodies,contracts)
    return dict(entry_modes=starts,routes=contracts,ordered_collisions=collisions,unparsed=warnings,
                schema=1,project_executed=False)


def facts(item):
    return dict(response=item.get('response_class'),model=item.get('response_model'),
                status=item.get('status'),guards=item.get('guards',''),
                failures=sorted((f['status'],f['condition'],f.get('helper',{}).get('expression',''))
                                for f in item.get('failures',[])))

def compare(left,right):
    """Report differences in declarations. Do not equate equal signatures with runtime parity."""
    a,b=left.get('behavior'),right.get('behavior')
    if not a or not b or a.get('schema')!=1 or b.get('schema')!=1:
        return dict(available=False,reason='missing_behavior_baseline',runtime_verified=False,changes=[])
    changes=[]
    def profiles(obj):
        by=defaultdict(list)
        for row in obj['routes']:
            by[row['endpoint']].append(facts(row))
        return {k:sorted(v,key=lambda x:json.dumps(x,sort_keys=True)) for k,v in by.items()}
    old,new=profiles(a),profiles(b)
    for endpoint in sorted(old.keys()|new.keys()):
        if old.get(endpoint)!=new.get(endpoint):
            changes.append(dict(kind='added' if endpoint not in old else 'removed' if endpoint not in new else 'contract',
                                endpoint=endpoint,before=old.get(endpoint,[]),after=new.get(endpoint,[])))
    def ordering(obj):
        return {(r['host'],r['app'],r['key']):r['candidates'] for r in obj['ordered_collisions']}
    x,y=ordering(a),ordering(b)
    for location in sorted(x.keys()|y.keys()):
        aa,bb=x.get(location,[]),y.get(location,[])
        before,after=([dict(handler=c['handler'],path=c['path'],line=c['order_line']) for c in seq] for seq in (aa,bb))
        # A renamed handler alone is not evidence that dispatch priority changed.
        if [c['path'] for c in aa]!=[c['path'] for c in bb] or (
           sorted(c['handler'] for c in aa)==sorted(c['handler'] for c in bb) and
           [c['handler'] for c in aa]!=[c['handler'] for c in bb]):
            changes.append(dict(kind='registration_order',endpoint=location[2],host=location[0],
                                app=location[1],before=before,after=after))
    modes=lambda s:sorted((v['command'],v['default']) for v in s['entry_modes'])
    if modes(a)!=modes(b):
        changes.append(dict(kind='entry_modes',before=modes(a),after=modes(b)))
    return dict(available=True,changes=changes,changed=len(changes),
                unparsed=sorted(set(a['unparsed']+b['unparsed'])),runtime_verified=False,
                compared_routes=[len(a['routes']),len(b['routes'])],
                note='Сравнение статических признаков. Совпадение не доказывает одинаковую работу программы.')

def describe(n):
    c=n.get('contract') or {}
    fields=[]
    for key,label in (('response_class','ответ'),('response_model','модель'),('status','статус')):
        if c.get(key):fields.append(label+' '+c[key])
    for f in c.get('failures',[]):
        fields.append('HTTP '+str(f['status'])+' при '+f['condition']+' (строка '+str(f['line'])+')')
    for s in c.get('order',[]):
        fields.append(f"порядок {s['position']} из {s['total']} в {s['host']}#{s['line']}")
    return ' · '.join(fields)

def read(g,args):
    from .knowledge_tools import require_graph, page
    from .adapter_web import normalize_url
    try:
        require_graph(g)
        data=g.data.get('behavior',{})
        source='index'
    except ValueError:
        from .following import preview
        data=preview(g.root).get('behavior',{})
        source='working'
    mode=args.get('mode','routes')
    field={'routes':'routes','order':'ordered_collisions','commands':'entry_modes','failures':'routes'}.get(mode)
    if not field:raise ValueError('Ожидается routes, order, commands или failures')
    rows=data.get(field,[])
    if mode=='failures':rows=[n for n in rows if n.get('failures')]
    q=args.get('query','').strip()
    if q:
        method,_,path=q.partition(' ')
        if path.startswith('/') and mode!='commands':
            rows=[r for r in rows if r.get('endpoint',r.get('key','')).split(' ')[0]==method.upper() and
                  normalize_url(r.get('endpoint',r.get('key','')).partition(' ')[2])==normalize_url(path)]
        else:
            rows=[r for r in rows if q.casefold() in json.dumps(r,ensure_ascii=False).casefold()]
    return dict(page(rows,args),mode=mode,source=source,analyzed=len(data.get('routes',[])),
                unresolved_sources=data.get('unparsed',[])[:20],runtime_verified=False,
                limitation='Прямые объявления Python и FastAPI. Порядок относится к явным подключениям одного приложения.')

def entry_hints(root,files):
    for path in sorted(files):
        if not path.endswith('.py') or is_test_path(path):continue
        text=read_text(root,path)
        if not text or '__main__' not in text or 'add_argument' not in text:continue
        try:entries=modes(ast.parse(text),path)
        except (ValueError,SyntaxError,RecursionError):continue
        for n in entries:
            yield dict(n,source=n['path'],cwd='.',kind='check' if n['mode']=='check' else 'run',
                       origin='argparse')
