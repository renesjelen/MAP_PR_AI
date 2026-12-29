"""Explainable grouping from file paths, structural links and declared project rules.

No imports of the target and no reading of docstrings, manifests of concepts,
prior map text, keywords or commits. The same projection runs in the observer.
"""
from collections import Counter, defaultdict
from .paths import is_test_path

# Only structural links with identifiable endpoints participate in grouping.
CORE={'imports','calls','inherits','depends_on','renders','calls_api','handled_by','reads','writes'}
AUX={'covers','runs','calls_ref','guarded_by'}
MARKERS={'cargo.toml','pyproject.toml','package.json','go.mod','pom.xml','build.gradle',
         'build.gradle.kts','cmakelists.txt','composer.json','mix.exs','project.clj'}
DEPLOY={'compose.yaml','compose.yml','docker-compose.yaml','docker-compose.yml'}
RESOURCE={'.html','.htm','.jinja','.jinja2','.css','.scss','.less','.svg','.ico','.webp','.png','.mustache','.hbs'}
START={'__main__.py','main.py','main.rs','main.go','program.cs','main.ts','main.js','manage.py',
       'main.cpp','main.c','main.java','app.py','server.js','server.ts','startup.cs','main.kt'}
ROLES={
    'tests':'Тесты', 'test':'Тесты', 'spec':'Тесты', 'specs':'Тесты',
    'models':'Модели', 'entities':'Сущности','schemas':'Схемы данных','migrations':'Миграции',
    'views':'Представления','templates':'Шаблоны','static':'Ресурсы интерфейса','assets':'Ресурсы интерфейса',
    'handlers':'Обработчики','controllers':'Контроллеры','routes':'Маршруты','routers':'Маршруты',
    'services':'Сервисы','workers':'Фоновые задачи','middleware':'Промежуточные обработчики',
    'scripts':'Сценарии','tools':'Инструменты','components':'Компоненты','plugins':'Расширения',
    'pages':'Страницы','adapters':'Адаптеры','repositories':'Доступ к данным','docs':'Документация'}
WHY={'configured':'Правило проекта','documented':'Авторская разметка','root':'Файлы в корне',
     'directory':'Верхний каталог','package':'Признак пакета или развёртывания','layer':'Отдельный слой по пути и составу',
     'folder':'Вложенный каталог','links':'Связи внутри каталога','component':'Обособленная группа зависимостей',
     'branch':'Несколько дочерних каталогов'}

def directory(path):
    return path.rpartition('/')[0]

def leaf(path):
    return path.rsplit('/',1)[-1].casefold()

def prefixes(path):
    items=path.split('/')[:-1]
    return ['/'.join(items[:i]) for i in range(1,min(12,len(items))+1)]

def edges(graph,nodes,paths):
    for e in graph.get('edges',[]):
        rel=e['rel']
        if rel not in CORE and rel not in AUX:continue
        a=nodes.get(e['from'],{}).get('path')
        b=nodes.get(e['to'],{}).get('path')
        if a==b or a not in paths or b not in paths:continue
        weak=e.get('how') in ('unique','url_only','name','ambiguous')
        yield a,b,rel,weak,e.get('line',0) or 0

def partition(paths,strong,minimum):
    """Select the deepest supported directory. Never create a cluster per isolated file."""
    children=defaultdict(set)
    direct=defaultdict(list)
    totals=Counter()
    for path in sorted(paths):
        dirs=prefixes(path)
        totals.update(dirs)
        direct[dirs[-1] if dirs else ''].append(path)
        for parent,child in zip(dirs,dirs[1:]):children[parent].add(child)
    accepted={}
    for folder in sorted(totals):
        entries=direct[folder]
        n=totals[folder]
        internal=sum(directory(p)==folder for a in entries for p in strong.get(a,()))//2
        named=leaf(folder) in ROLES or (entries and all(is_test_path(p) for p in entries))
        marker=any(leaf(p) in MARKERS or leaf(p).endswith(('.csproj','.fsproj','.sln')) for p in entries)
        parent=directory(folder)
        # Homogeneous nested resources inherit their parent's boundary. A deploy
        # definition or a package initializer is stronger evidence than size.
        def asset(p):
            return '.'+leaf(p).rsplit('.',1)[-1] in RESOURCE
        if any(leaf(p) in DEPLOY for p in entries):why='package'
        elif marker and n>=2:why='package'
        elif (parent and entries and direct.get(parent) and all(map(asset,entries))
              and all(map(asset,direct[parent])) and not children.get(folder)):continue
        elif n>=2 and any(leaf(p)=='__init__.py' for p in entries) and len(entries)>=2:why='package'
        elif '/' not in folder:why='directory'
        elif n<minimum:continue
        elif named and len(entries)>=2:why='layer'
        elif internal and len(entries)>=2:why='links'
        elif len(entries)>=minimum:why='folder'
        elif len(children[folder])>=2:why='branch'
        else:continue
        accepted[folder]=why
    placement={}
    for path in sorted(paths):
        group=next((d for d in reversed(prefixes(path)) if d in accepted),'')
        placement[path]=(group or 'корень',accepted.get(group,'root'),group)
    # Flat repositories can still contain independent components. Do not scatter
    # a directory of tests or disjoint single-file helpers into micro-groups.
    by=defaultdict(list)
    for p,(g,_,_) in placement.items():by[g].append(p)
    for g,files in sorted(by.items()):
        if len(files)<2*minimum:continue
        code={p for p in files if not is_test_path(p) and leaf(p) not in MARKERS}
        if len(code)<2*minimum:continue
        seen=set()
        parts=[]
        for seed in sorted(code):
            if seed in seen:continue
            part=set()
            pending=[seed]
            while pending:
                p=pending.pop()
                if p in seen:continue
                seen.add(p)
                part.add(p)
                pending.extend(q for q in strong.get(p,()) if q in code and q not in seen)
            if len(part)>=minimum:parts.append(part)
        if not (2<=len(parts)<=32 and sum(map(len,parts))*3>=len(code)*2):continue
        for part in parts:
            anchor=min(part,key=lambda p:(leaf(p) not in START,-len(strong[p]&part),p))
            prefix=placement[anchor][2]
            label=g+' · '+anchor[len(prefix)+1 if prefix else 0:]
            if label in by:continue
            for p in part:placement[p]=(label,'component',prefix)
    return placement

def attach(graph,config,rules,origin):
    nodes={n['id']:n for n in graph['nodes']}
    files={n['path']:n for n in nodes.values() if n['kind']=='file'}
    links=list(edges(graph,nodes,files))
    strong=defaultdict(set)
    inbound=defaultdict(set)
    for a,b,rel,weak,_ in links:
        if weak or rel not in CORE or is_test_path(a) or is_test_path(b):continue
        strong[a].add(b)
        strong[b].add(a)
        inbound[b].add(a)
    inferred=not rules and config.architecture.get('mode','auto')=='auto'
    if inferred:
        mapping=partition(files,strong,config.architecture.get('min_files',3))
    else:
        mapping={}
        for p,f in files.items():
            match=max((r for r in rules if p==r or p.startswith(r.rstrip('/')+'/')),key=len,default='')
            mapping[p]=(f['group'],origin if match else ('directory' if '/' in p else 'root'),
                        match or (p.split('/')[0] if '/' in p else ''))
    groups=defaultdict(list)
    signals=defaultdict(Counter)
    routes=defaultdict(list)
    tests=defaultdict(set)
    evidence=defaultdict(Counter)
    reasons=defaultdict(set)
    roots=defaultdict(set)
    for path,(group,reason,prefix) in sorted(mapping.items()):
        f=files[path]
        f['group_basis']=reason
        f['group_prefix']=prefix
        f['group_inferred']=reason not in ('configured','documented')
        groups[group].append(path)
        reasons[group].add(reason)
        roots[group].add(prefix)
        if is_test_path(path):signals[group]['tests']+=1
        if leaf(path) in START:signals[group]['entry_candidates']+=1
    for n in nodes.values():
        path=n.get('path')
        if path not in mapping:continue
        group=mapping[path][0]
        if 'group' in n:n['group']=group
        if n['kind'] in ('route','ui','table','service'):
            signals[group][n['kind']]+=1
            if n['kind']=='route':routes[path].append(n['label'])
    deps={}
    for a,b,rel,weak,line in links:
        left,right=mapping[a][0],mapping[b][0]
        if weak:
            evidence[left]['name_only']+=1
            continue
        if rel=='covers' or is_test_path(a):
            if not is_test_path(b):tests[right].add(a)
            continue
        if left==right:
            evidence[left]['internal']+=1
            continue
        evidence[left]['outgoing']+=1
        evidence[right]['incoming']+=1
        d=deps.setdefault((left,right),dict(source=left,target=right,count=0,relations=Counter(),examples=[]))
        d['count']+=1
        d['relations'][rel]+=1
        if len(d['examples'])<3 and not any(x['path']==a and x['target']==b for x in d['examples']):
            d['examples'].append(dict(path=a,line=line,relation=rel,target=b))
    dependencies=sorted(deps.values(),key=lambda d:(-d['count'],d['source'],d['target']))
    outgoing=defaultdict(list)
    incoming=defaultdict(list)
    for d in dependencies:
        outgoing[d['source']].append(d['target'])
        incoming[d['target']].append(d['source'])
    rows=[]
    for group,paths in sorted(groups.items(),key=lambda pair:(-len(pair[1]),pair[0])):
        ordered=sorted(paths,key=lambda p:(is_test_path(p),leaf(p) not in START,not routes.get(p),-len(inbound[p]),-len(routes.get(p,[])),p))
        purposes=sorted({ROLES[leaf(r)] for r in roots[group] if leaf(r) in ROLES})
        codes=sorted(reasons[group])
        hinted=any(c not in ('configured','documented') for c in codes)
        counts=evidence[group]
        reason=' · '.join(WHY[c] for c in codes)
        rows.append(dict(group=group,files=len(paths),origin=codes,inferred=hinted,reason=reason,
            roles=purposes,signals=dict(signals[group]),links=dict(counts),
            entry_files=ordered[:4],related_tests=sorted(tests[group])[:4],test_files=len(tests[group]),
            uses=outgoing[group][:5],used_by=incoming[group][:5],
            evidence='declared' if not hinted else 'structural' if counts['internal'] or 'package' in codes else 'path_only'))
    return dict(schema=1,mode='auto' if inferred else origin if rules else 'legacy',
                groups=rows,dependencies=dependencies,
                limit='Статические связи и признаки структуры. Назначение, полноту и фактические вызовы нужно сверить с кодом.')


def read(g,args):
    from .knowledge_tools import require_graph,page
    try:
        require_graph(g)
        graph,source=g.data,'index'
    except ValueError:
        from .following import preview
        graph,source=preview(g.root),'working'
    data=graph.get('architecture',{})
    if data.get('schema')!=1:raise ValueError('Нужна новая карта с разделом архитектуры')
    mode=args.get('mode','groups')
    query=args.get('query','').strip().replace(chr(92),'/')
    files={n['path']:n for n in graph['nodes'] if n['kind']=='file'}
    rows=data['groups']
    ids={r['group'] for r in rows}
    explicit=query in files
    if explicit:chosen={files[query]['group']}
    elif query in ids:chosen={query}
    elif query:
        q=query.casefold()
        chosen={r['group'] for r in rows if q in r['group'].casefold() or any(q in role.casefold() for role in r['roles'])}
        if not chosen:chosen={n['group'] for p,n in files.items() if q in p.casefold()}
    else:chosen=ids
    if mode=='groups':
        values=[r for r in rows if r['group'] in chosen]
    elif mode=='files':
        values=[dict(path=p,group=f['group'],basis=f['group_basis'],prefix=f['group_prefix'],
                     inferred=f['group_inferred'],language=f['sub'],test=is_test_path(p))
                for p,f in sorted(files.items()) if f['group'] in chosen and (not explicit or p==query)]
    elif mode=='dependencies':
        values=[d for d in data['dependencies'] if d['source'] in chosen or d['target'] in chosen]
    elif mode=='tests':
        nodes={n['id']:n for n in graph['nodes']}
        found=defaultdict(set)
        for a,b,rel,weak,line in edges(graph,nodes,files):
            if (not weak and is_test_path(a) and not is_test_path(b) and files[b]['group'] in chosen
                  and (not explicit or b==query)):
                found[a,b].add((rel,line))
        values=[dict(test=a,target=b,group=files[b]['group'],examples=[dict(relation=r,line=l) for r,l in sorted(links)[:3]])
                for (a,b),links in sorted(found.items())]
    else:raise ValueError('Допустимы groups, files, dependencies и tests')
    return dict(page(values,args),mode=mode,source=source,grouping=data['mode'],group_count=len(rows),
                query_scope='file' if explicit and mode in ('files','tests') else 'group',
                tests_executed=False,limitation=data['limit'])


def overview(arch,source):
    if not arch:return None
    return dict(mode=arch['mode'],source=source,total=len(arch['groups']),tool='architecture_map',
                largest=[dict(group=r['group'],files=r['files'],evidence=r['evidence']) for r in arch['groups'][:6]])
