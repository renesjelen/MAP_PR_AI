"""Repository discovery without loading project code or executing project commands."""
from __future__ import annotations

from collections import Counter
from pathlib import Path, PureWindowsPath
import re

from .config import load_config, load_config_public, private
from .context import tracked_files
from .freshness import MODEL, WORKFLOW, local, verify_public
from .languages import language_of
from .paths import is_test_path
from .release import read_json, require, words
from .worklog import last_handoff

BASICS = {
    'before':['Уточнить ожидаемый результат и условия отказа.',
              'Сверить версию, активные исходники, вызывающий код и общие ресурсы.',
              'Определить способ проверки и восстановления.'],
    'during':['Сохранить действующие контракты и соседние сценарии.',
              'Ограничить правки задачей. Проверить ошибки и повторные операции.'],
    'after':['Перед обновлением карты зафиксировать влияние и изменения.',
             'Разделить результаты стенда и реальной среды, отметить непроверенное.',
             'Обновить документацию и карту. Оставить следующий шаг.']}
DIRECTIVES = ('AGENTS.override.md','AGENTS.md','CLAUDE.md','.github/copilot-instructions.md')


def document(root, name, *, directory=False):
    require(words(name) and '\\' not in name and not private(name) and
            not any(x.casefold() in ('.git','.ssh','.aws') or PureWindowsPath(x).is_reserved() for x in name.split('/')),
            'Нужен открытый относительный путь проекта')
    path=local(root,name)
    require(path.is_dir() if directory else path.is_file(),'Путь не найден: '+name)
    return path


def scope_path(root, name):
    require(words(name) and '\\' not in name and not private(name) and not name.startswith('/')
            and not any(x in ('.','..','') or x.casefold() in ('.git','.ssh','.aws')
                        or PureWindowsPath(x).is_reserved() for x in name.split('/')), 'Недопустимый путь задачи')
    local(root,name)
    return name


def instructions(root, paths):
    dirs={Path('.')}
    for name in paths:
        dirs.update(Path(name).parents)
    guides=[]
    for base in sorted(dirs,key=lambda d:(len(d.parts),str(d))):
        for file in DIRECTIVES:
            rel=(base/file).as_posix()
            if local(root,rel).is_file():
                guides.append(rel)
    return guides


def health(root):
    cfg=load_config_public(root)
    if not local(root,cfg.graph).is_file():
        return dict(ok=False,status='not_indexed',next='Проверить исключения, выполнить init при отсутствии конфига и update на исходной версии.')
    try:
        value=verify_public(root)
    except (ValueError,TypeError,KeyError,OSError):
        return dict(ok=False,status='invalid',errors=['Public verification failed; run local verify for details'])
    changed={k:len(v) for k,v in value.get('changes',{}).items() if v}
    status='current' if value['ok'] else 'changed' if changed or value.get('stale_inputs') else 'unverified'
    missing, total = value.get('unfinished'), value.get('rows')
    scope_unresolved=bool(value.get('scope_unresolved'))
    descriptions = dict(total=total, unfinished=missing,
                        complete=missing == 0 and not scope_unresolved if missing is not None else None)
    if scope_unresolved:
        descriptions['scope_unresolved']=True
    if missing:
        descriptions['action'] = 'Есть незаполненные описания. Сверить смысл с авторской документацией и кодом.'
    return dict(ok=value['ok'],status=status,revision=value.get('revision'),changes=changed,errors=value.get('errors',[])[:6],
                descriptions=descriptions, http_review=value.get('http_review'), parsing=value.get('parsing'),
                unfinished=value.get('unfinished'),next='task_prepare' if value['ok'] else
                'Сохранить старый индекс и проверить detect_changes до update.')


def environment(root, paths):
    langs=Counter()
    for item in paths:
        lang=language_of(item)
        if lang:
            langs[lang.id]+=1
    manifests=sorted(p for p in paths if Path(p).name in {
        'Cargo.toml','pyproject.toml','requirements.txt','package.json','go.mod','pom.xml',
        'Dockerfile','compose.yaml','docker-compose.yml','CMakeLists.txt','Makefile','Justfile',
        'build.gradle','global.json','composer.json','Gemfile','.python-version','.nvmrc'}
        or p.endswith(('.sln','.csproj','.fsproj')))
    return dict(languages=dict(langs.most_common()),manifests=manifests,files=len(paths),
                test_files=sum(is_test_path(p) for p in paths),git=(root/'.git').exists(),
                installed_dependencies_checked=False)


def commands(root, env, paths, policy):
    result=[]
    def add(command,source,kind):
        result.append(dict(command=command,source=source,cwd=Path(source).parent.as_posix(),
                           kind=kind,origin='inferred',verified=False))
    for source in env['manifests']:
        path=document(root,source)
        if path.name=='package.json' and path.stat().st_size<=512000:
            try:
                doc=read_json(path)
            except ValueError:
                continue
            scripts=doc.get('scripts') if isinstance(doc,dict) else None
            if not isinstance(scripts,dict):
                continue
            manager='npm'
            hint=str(doc.get('packageManager','')).split('@')[0]
            if hint in ('npm','pnpm','yarn','bun'):
                manager=hint
            for key,kind in [('dev','run'),('start','run'),('build','build'),('lint','check'),('test','test')]:
                if words(scripts.get(key)):
                    add(manager+' run '+key,source,kind)
        elif path.name=='Cargo.toml':
            add('cargo check',source,'check')
            add('cargo test',source,'test')
        elif path.name=='go.mod':
            add('go test ./...',source,'test')
        elif path.suffix in ('.csproj','.fsproj','.sln'):
            add('dotnet build "'+path.name+'"',source,'build')
            if 'test' in path.name.casefold() or path.suffix=='.sln':
                add('dotnet test "'+path.name+'"',source,'test')
    tests=sorted(p for p in paths if p.endswith('.py') and is_test_path(p))
    if tests:
        result.append(dict(command='python -m pytest',source=tests[0],cwd='.',kind='test',
                           origin='inferred',verified=False))
    declared=[dict(value,id=key,origin='declared',verified=False) for key,value in policy.get('commands',{}).items()]
    return declared+result


def discover(root, policy, args, view):
    if view=='project_health':
        return health(root)
    cfg=load_config(root)
    files=set(tracked_files(root,config=cfg))
    env=environment(root,files)
    if view=='project_environment':
        return env
    from .knowledge import collect
    evidence=collect(root,cfg,files)
    cmds=commands(root,env,files,policy)
    known={entry.get('command') for entry in cmds}
    from .behavior import entry_hints
    for cmd in list(entry_hints(root,files))+evidence['commands']:
        if cmd['command'] not in known:
            cmds.append(cmd)
            known.add(cmd['command'])
    if view=='project_commands':
        return dict(commands=cmds,warning='Проверить источник, каталог и побочные эффекты перед запуском.')
    paths={scope_path(root,p) for p in args.get('paths',[])}
    guides=instructions(root,paths)
    md=(cfg.map_files or ['docs/PROJECT-MAP.md'])[0]
    for name in ['README.md',md,'docs/DECISIONS.md','CONTRIBUTING.md',MODEL,WORKFLOW]:
        if not private(name) and local(root,name).is_file() and name not in guides:
            guides.append(name)
    labels=policy.get('entrypoints',{})
    common={'app.py','main.py','server.py','main.rs','lib.rs','index.js','index.ts',
            'main.ts','main.go','program.cs','index.html','__main__.py'}
    candidates=sorted(p for p in files if Path(p).name.casefold() in common and not is_test_path(p))
    from .knowledge_tools import discover as documented
    source_report=documented(root,cfg,evidence)
    groups=cfg.groups or source_report.pop('groups',{})
    source_report.pop('groups',None)
    for r in source_report['sources']:
        if r['path'] not in guides:guides.append(r['path'])
    overview=dict(name=cfg.title or root.name,purpose=policy.get('purpose'),read_first=guides,
                  entrypoints=labels,entrypoint_candidates=candidates[:12],candidates_total=len(candidates),
                  groups=groups,knowledge=source_report)
    if local(root,MODEL).is_file():
        try:
            model=read_json(local(root,MODEL))
            active=model['active']
            p=model['profiles'][active]
            overview['declared_release']=dict(profile=active,version=p['version'],files=len(p['pins']))
        except (ValueError,KeyError,TypeError):
            overview['release_error']='Проверьте release.json'
    if view=='project_overview':
        return overview
    status=health(root)
    handoff=last_handoff(root,args.get('task'))
    if handoff:
        handoff={k:handoff[k] for k in ('task','at','data')}
    return dict(overview=overview,health=status,
                environment={**env,'manifests':env['manifests'][:10],'manifest_count':len(env['manifests'])},
                commands=cmds[:8],commands_total=len(cmds),last_handoff=handoff,
                collaboration=BASICS,
                connection={'mcp':'map.cmd mcp-config --root <project>',
                            'cli':'map.cmd call --root <project> agent_start'},
                next_tools=['applicable_rules','known_incidents','task_prepare','context_many',
                            'get_symbol_source','change_review','task_complete','agent_handoff'])
