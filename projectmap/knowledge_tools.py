"""Read documented claims separately from observed or inferred dependencies."""
import subprocess
import re
from collections import defaultdict, Counter
from .knowledge import collect, summary, allowed, clean
from .context import tracked_files
from .config import load_config
from .freshness import local, differences, sha
from .adapter_web import normalize_url


def revision(root):
    if not (root/'.git').exists():return None
    try:
        rev=git(root,'rev-parse','HEAD').strip()
        if re.fullmatch('[a-f0-9]{40,64}',rev):return rev
    except ValueError:pass
    return None

def indexes(root,cfg):
    found=[]
    for path in [cfg.graph,'.projectmap/out/map.html','docs/project-map/graph-modules.json']:
        try:
            f=local(root,path)
            if f.is_file():found.append(dict(path=path,checked=False))
        except (ValueError,OSError):pass
    try:
        folder=local(root,'data')
        if folder.is_dir():
            for f in sorted(folder.glob('*map*'))[:80]:
                if f.suffix.lower() not in ('.db','.sqlite','.json','.sqlite3'):continue
                path=f.relative_to(root).as_posix()
                if allowed(path) and local(root,path).is_file():
                    found.append(dict(path=path,checked=False))
    except (ValueError,OSError):pass
    return found


def discover(root,cfg,data):
    return dict(summary(data),previous_outputs=indexes(root,cfg),groups=data['groups'],
                version_control=revision(root),
                tools=['project_knowledge','entity_atlas','function_history'])


def page(items,args):
    start,limit=args.get('offset',0),args.get('limit',10)
    if type(start)!=int or start<0 or type(limit)!=int or not 1<=limit<=100:
        raise ValueError('Некорректная страница')
    return dict(total=len(items),items=items[start:start+limit],
                next_offset=start+limit if start+limit<len(items) else None)


def lookup(root,args,g=None):
    if args.get("mode")=="annotations":
        if g is None:raise ValueError("Annotation view requires a current verified graph")
        require_graph(g)
        from .freshness import verify
        if not verify(root).get("ok"):raise ValueError("Annotation view is stale; update first")
        records=g.data.get("row_annotations",[])
        q=args.get("query","").casefold().strip().split()
        rows=[r for r in records if all(t in " ".join((r["id"],r["key"],r["text"],r["reason"])).casefold() for t in q)]
        from .scope import authority
        source='active_pinned_source_excerpt' if authority(root) is not None else 'verified_annotation_ledger'
        return dict(read_from=source,summary={"annotations":len(records),
            "unresolved":sum(r["status"]=="unresolved" for r in records),"enforced":False,
            "note":"Exact pinned active source excerpt; unproved authored prose withheld" if source=='active_pinned_source_excerpt' else "Unresolved prior identity is not current source proof"},
            **page(rows,args))
    cfg=load_config(root)
    data=collect(root,cfg,tracked_files(root,config=cfg))
    mode=args.get('mode','all')
    parts={'concept':data['concepts'],'link':data['links'],'inventory':data['inventory'],
           'issues':data['issues'],'sources':data['sources'],'command':data['commands'],
           'invariant':[n for n in data['notes'] if n['type']=='invariant'],
           'decision':[n for n in data['notes'] if n['type']=='decision']}
    if mode=='missing':
        rows=[dict(category='inventory',**r) for r in data['inventory'] if r['status']!='present']
        rows.extend(dict(category='concept',**r) for r in data['concepts'] if r['binding']=='unresolved')
    else:
        if mode!='all' and mode not in parts:raise ValueError('Неизвестный режим project_knowledge')
        rows=[dict(category=k,**r) for k,v in parts.items() if mode in ('all',k) for r in v]
    q=args.get('query','').strip().casefold()
    if q:
        terms=q.split()
        rows=[r for r in rows if all(t in ' '.join(map(str,r.values())).casefold() for t in terms)]
        rows.sort(key=lambda r:r.get('id','').casefold()!=q)
    return dict(summary=summary(data),previous_outputs=indexes(root,cfg),
                read_from='current_documents',**page(rows,args))


def require_graph(g):
    cfg=load_config(g.root)
    if local(g.root,cfg.graph)!=g.path or not g.path.is_file():
        raise ValueError('Нет индекса. Сначала выполните update.')
    g.reload()
    from . import __version__
    if g.data.get('source',{}).get('version')!=__version__ or any(differences(g.root,g.data,cfg).values()):
        raise ValueError('Карта устарела. Сверьте изменения и выполните update.')


def git(root,*params):
    try:
        result=subprocess.run(['git','--no-pager','-C',str(root),'--no-optional-locks',
            '-c','core.fsmonitor=false','-c','log.showSignature=false',*params],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12,check=True)
        return result.stdout.decode('utf8','replace')
    except (OSError,subprocess.SubprocessError) as exc:
        raise ValueError('История выбранного диапазона недоступна') from exc


def history(g,args):
    require_graph(g)
    q=args.get('query','')
    targets=[n for n in g.nodes.values() if n['kind']=='symbol' and
             q in (n['id'],n['id'][4:],n['label'])]
    if not q or len(targets)!=1:
        raise ValueError('Нужен один символ. Уточните путь и имя через путь::имя.')
    n=targets[0]
    p=n['path']
    start,end=n.get('line'),n.get('end_line')
    if not allowed(p) or not start or not end or end<start:raise ValueError('Неизвестны границы функции')
    from pathlib import Path
    if Path(git(g.root,'rev-parse','--show-toplevel').strip()).resolve()!=g.root.resolve():
        raise ValueError('Нужен корень собственного репозитория Git')
    if git(g.root,'--literal-pathspecs','status','--porcelain','--',p).strip():
        raise ValueError('Файл отличается от HEAD. Историю строк нужно сверить вручную.')
    limit=args.get('limit',5)
    rev=git(g.root,'rev-parse','HEAD').strip()
    if not re.fullmatch('[a-f0-9]{40,64}',rev):raise ValueError('Не удалось определить HEAD')
    text=git(g.root,'log','--no-ext-diff','--no-textconv','--no-patch','-n',str(limit),
             '--format=%H%x09%as%x09%s','-L',f'{start},{end}:{p}',rev)
    entries=[]
    for line in text.splitlines():
        fields=line.split('\t',2)
        if len(fields)==3 and re.fullmatch('[a-f0-9]{40,64}',fields[0]):
            entries.append(dict(commit=fields[0],date=fields[1],subject=clean(fields[2],220)))
    if sha(local(g.root,p))!=g.nodes['file:'+p]['content_sha256']:raise ValueError('Файл изменился')
    return dict(symbol=n['id'],head=rev,commits=entries,executed='git log -L',
                warning='Сообщения коммитов описывают изменения. Причину сверяйте с решениями и кодом.')


def adjacency(graph):
    out,inc=defaultdict(list),defaultdict(list)
    for e in graph.get('edges',[]):
        out[e['from']].append(e)
        inc[e['to']].append(e)
    return out,inc


def card(nodes,out,inc,identity,limit=20):
    n=nodes[identity]
    rows=[]
    seen=set()
    def add(edge,via=None):
        target=edge['to'] if edge['from']==(via or identity) else edge['from']
        if target not in nodes:return
        key=(target,edge['rel'],via)
        if key in seen:return
        seen.add(key)
        item=nodes[target]
        evidence='document' if edge['rel'].startswith('m:') else 'inferred' if edge.get('how') in ('unique','url_only') else 'static'
        rows.append(dict(direction='out' if edge['to']==target else 'in',relation=edge['rel'],
                         id=target,label=item['label'],path=item.get('path'),line=item.get('line'),
                         source=edge.get('source'),source_line=edge.get('line'),via=via,
                         how=edge.get('how'),evidence=evidence))
    for e in out.get(identity,[])+inc.get(identity,[]):
        add(e)
        if n['kind']=='route' and e['rel'] in ('handles','calls_api'):
            via=e['to'] if e['rel']=='handles' else e['from']
            for x in out.get(via,[])+inc.get(via,[]):
                if x['rel'] in ('reads','writes','covers','handled_by','reads_env','calls','calls_ref') and (
                    x['from']==via or x['rel'] in ('handled_by','covers')):
                    add(x,via)
        if n['kind']=='ui' and e['rel']=='handled_by':
            for x in out.get(e['to'],[]):
                if x['rel']=='calls_api':add(x,e['to'])
        if n['kind']=='table' and e['rel'] in ('reads','writes'):
            for x in inc.get(e['from'],[]):
                if x['rel']=='handles':add(x,e['from'])
    priorities=('handles','guarded_by','writes','reads','depends_on','calls_api','handled_by','covers','reads_env')
    rows.sort(key=lambda r:(priorities.index(r['relation']) if r['relation'] in priorities else len(priorities),r['id']))
    result={k:n[k] for k in ('id','label','kind','path','line','handler','guards','deps','columns','column_details','contract','source','source_line','auto','tags') if k in n}
    result.update(counts=dict(Counter(r['relation'] for r in rows)),relations=rows[:limit],truncated=len(rows)>limit,
                  ambiguous_test_sites=len(n.get('http_test_candidates',[])))
    return result


def entity(g,args):
    require_graph(g)
    q=args.get('query','').strip().casefold()
    if not q:raise ValueError('Укажите сущность или адрес')
    kind=args.get('mode')
    candidates=[n for n in g.nodes.values() if (not kind or n['kind']==kind) and n['kind']!='commit']
    exact=[n for n in candidates if n.get('label','').casefold()==q or n['id'].casefold()==q or n['id'].split(':',1)[-1].casefold()==q]
    method,_,path=q.partition(' ')
    if path.startswith('/') and method in ('get','post','patch','put','head','delete','options') and kind in (None,'route'):
        exact=[n for n in candidates if n['kind']=='route' and n['label'].split(' ')[0].casefold()==method and
               normalize_url(n['label'].partition(' ')[2].casefold())==normalize_url(path)]
    if method in ('get','post','patch','put','head','delete','options') and path.startswith('/') and not exact:
        candidates=[]
    selected=exact or [n for n in candidates if q in (n['id']+' '+n.get('label','')+' '+n.get('path','')).casefold()]
    selected.sort(key=lambda n:(n['kind'],n['id']))
    result=page(selected,dict({'limit':5},**args))
    result['items']=[card(g.nodes,g.out,g.inc,n['id'],80) for n in result['items']]
    if kind=='column':
        tables=[n for n in g.nodes.values() if n['kind']=='table']
        matching=[dict(table=n['label'],**col) for n in tables for col in n.get('column_details',[])
                  if q in (col['name'].casefold(),(n['label']+'.'+col['name']).casefold())]
        result=page(matching,args)
        selected=matching
    result['ambiguous']=len(selected)>1
    result['warning']='Статические связи. Для совпадающих адресов проверьте сервис, порядок маршрутов и формат ответа. Выполнение тестов не подтверждено.'
    return result
