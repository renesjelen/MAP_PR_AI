"""Architecture and audit views derived from the indexed files, optionally scoped by release."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import PurePosixPath as Path

from .graphbuf import file_id
from .paths import is_test_path

MANIFESTS={'cargo.toml':'Cargo','cmakelists.txt':'CMake','package.json':'Node.js',
           'pyproject.toml':'Python','requirements.txt':'Python','go.mod':'Go',
           'pom.xml':'Maven','build.gradle':'Gradle','dockerfile':'Docker',
           'composer.json':'Composer'}
FRAMEWORKS={'fastapi':'FastAPI','starlette':'Starlette','flask':'Flask','django':'Django',
            'aiohttp':'aiohttp','sqlalchemy':'SQLAlchemy','express':'Express','react':'React',
            'vue':'Vue','axum':'axum','tokio':'Tokio','actix_web':'Actix Web',
            'Microsoft.AspNetCore':'ASP.NET Core','Microsoft.EntityFrameworkCore':'Entity Framework Core',
            'httplib.h':'cpp-httplib','boost':'Boost'}
CROSS={'calls','imports','calls_api','depends_on','runs','inherits','reads','writes'}
INFERRED={'unique','url_only'}


def annotate(ctx):
    """Attach the evidence to each file, so a scoped view never has to read other profiles."""
    for path,facts in ctx.facts.items():
        name=Path(path).name.casefold()
        evidence=ctx.nodes[file_id(path)]['analysis']
        manifest=MANIFESTS.get(name)
        if name=='configuration.xml' and 'http://v8.1c.ru/' in (ctx.text(path) or ''):
            manifest='1C metadata'
        if name.endswith(('.csproj','.fsproj','.vcxproj','.sln')):
            manifest='MSBuild'
        if name.startswith(('compose.','docker-compose.')) and name.endswith(('.yaml','.yml')):
            manifest='Docker Compose'
        if manifest:
            evidence['manifest']=manifest
        frameworks={}
        for imp in facts.imports:
            for module,title in FRAMEWORKS.items():
                if imp.module==module or imp.module.startswith((module+'.',module+'::',module+'/')):
                    frameworks.setdefault(title,imp.line)
        if facts.language=='bsl':
            frameworks['1C / BSL']=1
        if frameworks:
            evidence['frameworks']=frameworks
        if is_test_path(path):
            evidence['test']=True


def architecture(g,args):
    files={}
    frameworks=defaultdict(list)
    manifests=defaultdict(list)
    langs=Counter()
    entry=[]
    routes=Counter()
    roles=defaultdict(set)
    grouped=Counter()
    boundaries=Counter()
    examples={}
    limit=args.get('limit',20)
    for n in g.nodes.values():
        path=n.get('path','')
        if n['kind']=='file':
            data=n.get('analysis',{})
            files[path]=data
            grouped[n['group']]+=1
            if data.get('manifest'):
                manifests[str(Path(path).parent)].append(path)
                frameworks[data['manifest']].append({'path':path,'via':'manifest'})
            if data.get('language'):
                langs[data['language']]+=1
            if data.get('test'):
                roles['tests'].add(path)
            else:
                for tech,line in data.get('frameworks',{}).items():
                    frameworks[tech].append({'path':path,'line':line,'via':'language' if tech=='1C / BSL' else 'import'})
        elif n['kind']=='route':
            roles['http'].add(path)
            routes[n.get('framework') or 'HTTP']+=1
            entry.append({'kind':'route','name':n['label'],'path':path,'line':n.get('line')})
        elif n['kind']=='symbol' and n['label'] in ('Main','main','WinMain','wWinMain') and not is_test_path(path):
            roles['main_candidates'].add(path)
            entry.append({'kind':'candidate','name':n['id'][4:],'path':path,'line':n['line']})
        elif n['kind'] in ('service','ui','table'):
            roles[n['kind']].add(path)
    for edge in g.data['edges']:
        a,b=g.nodes[edge['from']],g.nodes[edge['to']]
        if edge['rel']=='calls_api':
            roles['http_clients'].add(a['path'])
        if edge['rel'] not in CROSS or a['group']==b['group'] or not a['group'] or not b['group']:
            continue
        key=(a['group'],b['group'],edge['rel'])
        boundaries[key]+=1
        examples.setdefault(key,dict(source=a['path'],target=b['path'],how=edge.get('how')))
    patterns=[]
    if roles.get('http_clients') and roles.get('http'):
        patterns.append('client-api')
    if len(manifests)>1:
        patterns.append('multiple-manifest-directories')
    if roles.get('service'):
        patterns.append('declared-services')
    output=dict(scope=args.get('profile','all-indexed'),files=len(files),languages=dict(langs),
        technologies={k:dict(count=len(v),evidence=v[:3]) for k,v in sorted(frameworks.items())},
        manifest_directories=len(manifests),manifests=dict(sorted(manifests.items())[:limit]),
        signals=patterns,roles={k:dict(files=len(v),examples=sorted(v)[:3]) for k,v in roles.items()},
        routes=dict(routes),entry_count=len(entry),entries=entry[:limit],
        group_count=len(grouped),groups=dict(grouped.most_common(limit)),boundary_count=len(boundaries),
        boundaries=[dict(source=a,target=b,relation=r,edges=count,example=examples[(a,b,r)])
                    for (a,b,r),count in boundaries.most_common(limit)])
    return json.dumps(output,ensure_ascii=False,indent=2)


def quality(g,args):
    from .freshness import verify_public
    from .release import step_evidence
    from .schema import validate_graph
    from . import __version__
    files=[n for n in g.nodes.values() if n['kind']=='file']
    calls=Counter()
    failures=[]
    file_only=Counter()
    languages=Counter()
    links=Counter()
    missing=[]
    overloads=[]
    inferred=[]
    tests=set()
    limit=args.get('limit',20)
    for node in files:
        data=node.get('analysis',{})
        calls.update(data.get('calls',{}))
        if not data.get('language') or data.get('tier')=='file':
            file_only[Path(node['path']).suffix.lower() or '(no extension)']+=1
        else:
            languages[data['language']]+=1
        if data.get('error'):
            failures.append({'path':node['path'],'error':data['error']})
    for n in g.nodes.values():
        if n['kind']=='symbol' and '#' in n['id'].partition('::')[2]:
            overloads.append(n['id'][4:])
    for edge in g.data['edges']:
        if edge.get('how') in INFERRED:
            inferred.append({'from':edge['from'],'to':edge['to'],'via':edge['how']})
        if edge['rel']=='covers':
            tests.add(g.nodes[edge['to']]['path'])
    if hasattr(g,'profile_journeys'):
        for rid,route in g.profile_journeys.items():
            for e in step_evidence(g,route,g.profile_paths):
                proofs=e['static_evidence']
                if not proofs:
                    links['no_static_path']+=1
                    missing.append({'journey':rid,'from':e['source'],'to':e['target']})
                elif all(proof['inferred'] for proof in proofs):
                    links['inferred']+=1
                else:
                    links['static']+=1
    try:
        check=verify_public(g.root,profile=args.get("profile"))
        if check.get('ok') and g.data.get('source',{}).get('version')!=__version__:
            check={'ok':False,'errors':['Сервер использует другой индекс']}
    except (OSError,ValueError,TypeError,KeyError) as err:
        check={'ok':False,'errors':[str(err)]}
    result=dict(scope=args.get('profile','all-indexed'),
        verification_scope=check.get('verification_scope','public'),fresh=check['ok'],
        unfinished=check.get('unfinished'),verification_errors=check.get('errors',[])[:limit],
        scope_unresolved=bool(check.get('scope_unresolved')),
        files=len(files),languages=dict(languages),file_only=dict(file_only.most_common(limit)),
        file_only_count=sum(file_only.values()),parser_issues=len(failures),issues=failures[:limit],
        extracted_calls=sum(calls.values()),resolution=dict(calls),
        inferred_edges=len(inferred),inference_examples=inferred[:limit],
        overloaded_bodies=len(overloads),overload_examples=overloads[:limit],
        files_linked_from_tests=len(tests),tests_executed=False,
        journey_edges=dict(links),missing_links=missing[:limit],
        graph_problems=dict(Counter(p.severity for p in validate_graph(g.data))))
    return json.dumps(result,ensure_ascii=False,indent=2)


def view_summary(files,nodes,edges):
    """Bound the interactive summary. Keep local observations out of public exports."""
    langs=Counter()
    stack={}
    errors=[]
    ambiguous=other=0
    for node in files.values():
        analysis=node.get('analysis',{})
        if analysis.get('language'):
            langs[analysis['language']]+=1
        else:
            other+=1
        if analysis.get('error'):
            errors.append(dict(path=node['path'],error=analysis['error']))
        ambiguous+=analysis.get('calls',{}).get('ambiguous',0)
        if not analysis.get('test'):
            for key in list(analysis.get('frameworks',{}))+[analysis.get('manifest')]:
                if key:
                    stack.setdefault(key,dict(path=node['path'],count=0))['count']+=1
    routes=[dict(path=n['path'],method=n['label']) for n in nodes.values() if n['kind']=='route' and n.get('path')]
    return dict(stack=stack,languages=dict(langs.most_common()),errors=len(errors),issues=errors[:10],
                ambiguous=ambiguous,file_only=other,inferred=sum(e.get('how') in INFERRED for e in edges),
                routes=len(routes),endpoints=routes[:10])
