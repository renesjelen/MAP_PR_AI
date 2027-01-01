"""Shared MAP_PR_AI portable and installed MCP/CLI launcher."""
import argparse
import json
import os
from pathlib import Path
import sys

PACKAGE = Path(__file__).resolve().parent
PORTABLE = (PACKAGE.parent/'map.cmd').is_file() and (PACKAGE.parent/'runtime/python.exe').is_file() and (PACKAGE.parent/'assets/grammars').is_dir()
HERE = PACKAGE.parent if PORTABLE else PACKAGE
from projectmap import cli
from projectmap.config import CONFIG_PATH,load_config,load_config_public,PUBLIC_CONFIG_ERROR
from projectmap.init import run_init,ensure_gitignore
from projectmap.journal import Journal

def models():
    from projectmap.descriptions import local
    return [i['id'] for m in local('api/v1/models')['models'] if m.get('type','llm')=='llm'
            for i in m.get('loaded_instances',[])]

def doctor(gpu):
    from projectmap.hybrid import LocalVectors
    from projectmap.languages import grammar_ids
    from projectmap.grammars import downloaded,parser_for
    from projectmap.budget import counter
    import numpy,networkx
    if not PORTABLE:
        import tree_sitter,tree_sitter_language_pack
        print('Python',sys.version.split()[0],sys.executable,'installed package; grammar cache is per project')
        print('Optional tokenizer: exact only with a verified local vocabulary; otherwise conservative UTF-8 bytes')
        if os.getenv('PROJECTMAP_NO_MODELS')=='1':
            print('Local models disabled for this process')
        else:
            print('Local model services are optional; no model requested by installed doctor')
        if gpu:
            raise ValueError('GPU doctor requires the optional portable AI runtime')
        return 0
    import tiktoken
    missing = set(grammar_ids())-downloaded(HERE)
    for lang in set(grammar_ids())-missing:
        parser_for(HERE,lang)
    exact = counter(HERE)('Hello world')==2
    print('Python',sys.version.split()[0],sys.executable,'o200k_base',exact,'missing grammars',sorted(missing))
    if os.getenv('PROJECTMAP_NO_MODELS')=='1':
        if gpu:raise ValueError('--gpu cannot be combined with disabled models')
        print('Local models disabled for this process')
        return int(bool(missing) or not exact)
    try:
        v = LocalVectors(HERE,'bge-m3:latest')
        print('Ollama bge-m3',any(m['name'].lower()==v.model for m in v.request('tags')['models']))
    except (OSError,ValueError,KeyError) as e:
        print('Ollama unavailable',type(e).__name__)
    try:
        print('LM Studio',models())
    except (OSError,ValueError,KeyError) as e:
        print('LM Studio unavailable',type(e).__name__)
    if gpu:
        from projectmap.local_rerank import LocalRerank
        scores = LocalRerank()('read file',['read file','other'])
        print('CUDA reranker',scores)
        if len(scores)!=2:
            return 2
    return int(bool(missing) or not exact)

def local_wheel(value):
    # A local pinned artifact is explicit, never a guess at a PyPI project name.
    from . import __version__
    import zipfile
    if value is None:
        raise ValueError('Installed MCP configuration needs --uvx-from /absolute/path/to/local-version.whl')
    path=Path(value).resolve(strict=True)
    if path.suffix!='.whl' or not path.is_file() or not path.name.startswith('projectmap-'+__version__+'-'):
        raise ValueError('Local wheel version must match this launcher')
    with zipfile.ZipFile(path) as wheel:
        metadata=[n for n in wheel.namelist() if n.endswith('.dist-info/METADATA')]
        if len(metadata)!=1:
            raise ValueError('Invalid local wheel metadata')
        with wheel.open(metadata[0]) as stream:
            info=stream.read(65537).decode('utf8')
        if len(info)>65536 or 'Name: projectmap' not in info.splitlines() or ('Version: '+__version__) not in info.splitlines():
            raise ValueError('Local wheel metadata version mismatch')
    return path

def settings(root,a):
    uvx_from=getattr(a,'uvx_from',None)
    if PORTABLE and uvx_from is None:
        command=Path(sys.executable).as_posix()
        args = ['-B','-X','utf8',(HERE/'map.py').as_posix(),'mcp','--root',root.as_posix()]
    else:
        wheel=local_wheel(uvx_from)
        command='uvx'
        args=['--from',str(wheel),'map-pr-ai','mcp','--root',str(root)]
    if getattr(a,'offline',False) or os.getenv('PROJECTMAP_OFFLINE')=='1':
        if command=='uvx':args.insert(0,'--offline')
        args.append('--offline')
    if getattr(a,'no_models',False):
        args.append('--no-models')
    if getattr(a,'compact_catalog',False):
        args.append('--compact-catalog')
    if a.codex or a.history:
        args.append('--codex' if a.codex else '--history')
    data = dict(command=command,args=args)
    toml = '[mcp_servers.map_pr_ai]\n'+''.join(k+' = '+json.dumps(v,ensure_ascii=False)+'\n' for k,v in data.items())+'startup_timeout_sec = 120\ntool_timeout_sec = 300\n'
    return toml,json.dumps({'mcpServers':{'map_pr_ai':data}},ensure_ascii=False,indent=2)

def install(root,a):
    path = root/'.codex/config.toml'
    if path.resolve()!=path:
        raise ValueError('Ссылка вместо конфига')
    try:
        import tomllib as tomli
    except ImportError:
        import tomli
    old = path.read_text(encoding='utf-8-sig') if path.exists() else ''
    block,_ = settings(root,a)
    prev = tomli.loads(old).get('mcp_servers',{}).get('map_pr_ai')
    if prev is not None:
        if prev!=tomli.loads(block)['mcp_servers']['map_pr_ai']:
            raise ValueError('Секция map_pr_ai уже существует с другими параметрами. Сравните с mcp-config.')
        return
    tomli.loads(old+'\n'+block)
    path.parent.mkdir(exist_ok=True)
    with path.open('a',encoding='utf8') as f:
        f.write('\n'+block)

def setup(root,a):
    from .schema import protect_existing_graph
    from .freshness import local, PRIMARY_PENDING
    if not local(root,PRIMARY_PENDING).is_file():
        protect_existing_graph(local(root,load_config(root).graph))
    config = root/CONFIG_PATH
    if not config.exists():
        result,lines = run_init(root)
        print(*lines,sep='\n')
        if result:
            raise ValueError('init failed')
    ensure_gitignore(root)
    if a.model:
        if os.getenv('PROJECTMAP_NO_MODELS')=='1':
            raise ValueError('--model cannot be combined with --no-models')
        name = a.model
        if name=='auto':
            names = models()
            if len(names)!=1:
                raise ValueError('Нужна одна загруженная LLM или явный --model ID')
            name = names[0]
        import yaml
        old = yaml.safe_load(config.read_text(encoding='utf8')) or {}
        if 'descriptions' not in old:
            with config.open('a',encoding='utf8') as f:
                f.write('\n'+yaml.safe_dump({'descriptions':dict(model=name,paths=['auto'],perspectives=True,neighbors=True)},allow_unicode=True))
        elif load_config(root).description_model!=name:
            raise ValueError('Измените существующий descriptions.model в config.yaml')
    if a.agent_guide:
        guide = root/'AGENTS.md'
        if guide.resolve()!=guide:
            raise ValueError('Ссылка вместо AGENTS.md')
        if not guide.exists() or '<!-- MAP_PR_AI -->' not in guide.read_text(encoding='utf8'):
            if PORTABLE:
                guide_text=(HERE/'GUIDE.md').read_text(encoding='utf8').replace('{MAP}',str(HERE/'map.cmd'))
            else:
                config_data=json.loads(settings(root,a)[1])['mcpServers']['map_pr_ai']
                guide_text=(
                    '# MAP_PR_AI (installed local wheel)\n\n'
                    'Use the configured MCP server; begin with agent_start, then task_prepare. '
                    'Verify saved source lines via get_symbol_source, and run regression_plan before update. '
                    'The map reads saved files only, not unsaved editor buffers. History is off unless explicitly enabled. '
                    'Do not interpret inferred links as observed execution.\n\n'
                    'Exact MCP configuration (keep the local wheel immutable):\n\n'
                    +json.dumps(config_data,ensure_ascii=False,indent=2)+'\n')
            with guide.open('a',encoding='utf8') as f:
                f.write('\n<!-- MAP_PR_AI -->\n'+guide_text)
    if a.install_mcp:
        install(root,a)

def main(argv):
    # Bundled defaults are a CLI execution choice, not a process-global
    # side effect of importing the launcher as a library or during collection.
    if PORTABLE:
        os.environ.setdefault('PROJECTMAP_GRAMMARS', str(HERE/'assets/grammars'))
        os.environ.setdefault('TIKTOKEN_CACHE_DIR', str(HERE/'assets/tokenizer'))
    cmds = 'setup memory update verify maintain adopt-legacy follow compare bsl-sync scip observations mcp mcp-config call measure sync note doctor selftest handoff-bundle register-check run-check rerun-plan checkpoint-task explain-line takeover-pair ts-links'.split()
    if argv and argv[0]=='core':
        return cli.main(argv[1:])
    if argv and argv[0] not in cmds+['-h','--help']:
        return cli.main(argv)
    p = argparse.ArgumentParser(description='MAP_PR_AI • core --help для команд ядра')
    sub = p.add_subparsers(dest='cmd',required=True)
    for name in cmds:
        s = sub.add_parser(name)
        if name=='doctor':
            s.add_argument('--gpu',action='store_true')
        if name in ('doctor','setup','update','call','mcp','mcp-config','adopt-legacy','maintain'):
            s.add_argument('--offline',action='store_true',help='No missing grammar downloads or model requests; prepare local caches first')
            s.add_argument('--no-models',action='store_true',help='Disable local model requests and GPU reranking for this process')
        if name in ('setup','mcp-config'):
            s.add_argument('--uvx-from',type=Path,help='Exact local wheel used for the MCP configuration')
        if name in ('doctor','selftest'):
            continue
        s.add_argument('--root',type=Path,required=True)
        if name=='maintain':
            s.add_argument('--apply',action='store_true',help='Explicitly refresh verified structure; no model by default')
            s.add_argument('--enrich',action='store_true',help='Explicit bounded local enrichment after structural update')
            s.add_argument('--max-items',type=int)
            continue
        if name=='explain-line':
            s.add_argument('--path',required=True)
            s.add_argument('--line',type=int,required=True)
            continue
        if name=='ts-links':
            s.add_argument('--index',type=Path,required=True)
            continue
        if name=='takeover-pair':
            s.add_argument('--left',required=True)
            s.add_argument('--right',required=True)
            continue
        if name in ('run-check','rerun-plan','checkpoint-task'):
            s.add_argument('--task',required=True)
            if name=='run-check':
                s.add_argument('--check',required=True)
            if name=='checkpoint-task':
                s.add_argument('--paths',nargs='+',default=[])
            continue
        if name=='register-check':
            s.add_argument('--task',required=True)
            s.add_argument('--receipt',required=True,help='observation-*.json in the task workflow directory')
            continue
        if name=='handoff-bundle':
            s.add_argument('--strict',action='store_true',help='Exit 2 on incomplete or stale transfer evidence')
            s.add_argument('--task',required=True)
            mode=s.add_mutually_exclusive_group()
            mode.add_argument('--publish',action='store_true')
            mode.add_argument('--recover',action='store_true')
            continue
        if name=='update':
            s.add_argument('--full',action='store_true',help='Принудительное полное построение')
        if name=='observations':
            action = s.add_mutually_exclusive_group(required=True)
            action.add_argument('--attach', type=Path, help='Журнал локального запуска Python')
            action.add_argument('--status', action='store_true')
            action.add_argument('--detach', action='store_true')
            s.add_argument('--at')
            s.add_argument('--query')
            continue
        if name=='scip':
            action = s.add_mutually_exclusive_group(required=True)
            action.add_argument('--snapshot', action='store_true', help='Ревизия для scip-python --project-version')
            action.add_argument('--attach', type=Path, help='Подключить готовый бинарный индекс SCIP')
            action.add_argument('--status', action='store_true')
            action.add_argument('--detach', action='store_true')
            continue
        if name=='follow':
            s.add_argument('--interval',type=int,default=10)
            times=s.add_mutually_exclusive_group()
            times.add_argument('--once',action='store_true')
            times.add_argument('--cycles',type=int)
            continue
        if name=='measure':
            s.add_argument('--task')
            s.add_argument('--max-tokens',type=int,default=768)
            continue
        if name!='note':
            s.add_argument('--codex',action='store_true')
        if name in ('setup','mcp','mcp-config','call'):
            s.add_argument('--history',action='store_true')
        if name in ('setup','mcp-config'):
            s.add_argument('--compact-catalog',action='store_true',help='Opt in to the compact MCP discovery catalog')
        if name=='mcp':
            catalog_mode=s.add_mutually_exclusive_group()
            catalog_mode.add_argument('--lean',action='store_true',help='Ограниченный каталог навигации и контекста')
            catalog_mode.add_argument('--compact-catalog',action='store_true',help='Opt in to native tool search, schema retrieval and invocation')
            s.add_argument('--compact-source',action='store_true',help='Краткий текст кода и локальные отметки одного клиента')
        if name=='setup':
            s.add_argument('--model')
            s.add_argument('--install-mcp',action='store_true')
            s.add_argument('--agent-guide',action='store_true')
        if name=='verify':
            s.add_argument('--complete',action='store_true')
        if name=='bsl-sync':
            s.add_argument('--plan',required=True)
            s.add_argument('--name',required=True)
            s.add_argument('--atlas-port',type=int,default=8000)
            s.add_argument('--serena-port',type=int,default=9121)
        if name=='compare':
            for key in ('suite','reference','candidate'):
                s.add_argument('--'+key, required=True)
        if name=='memory':
            s.add_argument('--entry',required=True)
            s.add_argument('--confirm')
        if name=='note':
            s.add_argument('--text',required=True)
        if name=='call':
            s.add_argument('tool')
            s.add_argument('--query')
            s.add_argument('--model',help='ID активной модели LM Studio для verify_task')
            s.add_argument('--args',default='{}')
            for option in ('profile','journey','target','mode','focus','session'):
                s.add_argument('--'+option)
            s.add_argument('--receiver', help='Полное имя класса из журнала наблюдений Python')
            s.add_argument('--at', help='Python: путь.py:строка вызова, --query без скобок')
            s.add_argument('--limit',type=int)
            s.add_argument('--subject')
            s.add_argument('--as-of')
            s.add_argument('--since')
            s.add_argument('--offset',type=int)
            s.add_argument('--radius',type=int)
            s.add_argument('--depth',type=int)
            s.add_argument('--compact',action='store_true',default=None)
            s.add_argument('--max-tokens',type=int)
            s.add_argument('--queries',nargs='+')
            s.add_argument('--paths',nargs='+')
            for field in ('task','summary','next','source','reason'):
                s.add_argument('--'+field)
            s.add_argument('--save',action='store_true')
    a = p.parse_args(argv)
    if getattr(a,'offline',False) or os.getenv('PROJECTMAP_OFFLINE')=='1':
        os.environ['PROJECTMAP_OFFLINE']='1'
        a.no_models=True
        if getattr(a,'model',None) and a.cmd=='setup':raise ValueError('--offline cannot be combined with --model')
    if getattr(a,'no_models',False):
        os.environ['PROJECTMAP_NO_MODELS']='1'
        os.environ['PROJECTMAP_RERANK']='0'
    if a.cmd=='doctor':
        return doctor(a.gpu)
    if a.cmd=='selftest':
        if not (HERE/'tests').is_dir():
            raise ValueError('Selftest requires the separate source test suite; installed MCP wheel contains no project tests.')
        import pytest
        # The test projects must not inherit a parent repository's ignore rules.
        import tempfile
        tmp = str(Path(tempfile.gettempdir()).resolve())
        os.environ['GIT_CEILING_DIRECTORIES'] = os.pathsep.join(
            filter(None, [tmp, os.environ.get('GIT_CEILING_DIRECTORIES')]))
        os.environ.pop('PROJECTMAP_GRAMMARS',None)
        os.environ.pop('TIKTOKEN_CACHE_DIR',None)
        return pytest.main(['-q','-p','no:cacheprovider',str(HERE/'tests')])
    root = a.root.resolve(strict=True)
    if not root.is_dir() or HERE.is_relative_to(root):
        raise ValueError('Укажите отдельный каталог проекта')
    if a.cmd in ('explain-line','takeover-pair','ts-links'):
        from projectmap.continuation_tools import report
        print(json.dumps(report(root,a),ensure_ascii=False,indent=2))
        return 0
    if a.cmd in ('run-check','rerun-plan','checkpoint-task'):
        from projectmap.check_runner import run,advice
        if a.cmd=='run-check':
            result=run(root,a.task,a.check)
        elif a.cmd=='rerun-plan':
            result=advice(root,a.task)
        else:
            from projectmap.checkpoint_task import save
            result=save(root,a.task,a.paths)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 2 if a.cmd=='run-check' and result['recorded']!='PASS' else 0
    if a.cmd=='register-check':
        from projectmap.check_import import register
        result=register(root,a.task,a.receipt)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result['recorded']=='PASS' else 2
    if a.cmd=='handoff-bundle':
        from projectmap.handoff_bundle import publish,status,recover
        from projectmap.scope import guard_call
        handler=publish if a.publish else recover if a.recover else status
        result=guard_call(root,'handoff-bundle',{},handler,lambda:handler(root,a.task))
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if a.strict and not result.get('transfer',result.get('handoff',{}).get('transfer',{})).get('strict_ready'):
            return 2
        return 0
    if a.cmd=='observations':
        from projectmap.observed import command
        if (a.at or a.query) and not (a.status and a.at and a.query):
            raise ValueError('Укажите --at и --query вместе с --status')
        print(json.dumps(command(root, a), ensure_ascii=False))
        return 0
    if a.cmd=='scip':
        from projectmap.scip import command
        try:
            print(json.dumps(command(root, a), ensure_ascii=False))
        except ImportError as exc:
            raise ValueError('Для чтения SCIP требуется protobuf. Проверьте комплект.') from exc
        return 0
    if a.cmd=='mcp-config':
        print(*settings(root,a),sep='\n')
        return 0
    for rel in ('.projectmap',CONFIG_PATH,'.projectmap/out','.gitignore'):
        if (root/rel).resolve()!=root/rel:
            raise ValueError('Ссылка вместо '+str(rel))
    if a.cmd=='maintain':
        from projectmap.maintenance import run
        result=run(root,apply=a.apply,enrich=a.enrich,max_items=a.max_items)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return int(a.apply and (result.get('after',{}).get('structure')!='current' or not result.get('enrich',{'ok':True}).get('ok')))
    if a.cmd=='adopt-legacy':
        from projectmap.row_annotations import prepare_legacy_adoption
        print(json.dumps(prepare_legacy_adoption(root),ensure_ascii=False,indent=2))
        return 0
    if a.cmd=='measure':
        from projectmap.brief import measure
        print(json.dumps(measure(root,a.task,a.max_tokens),ensure_ascii=False,indent=2))
        return 0
    if a.cmd=='follow':
        from projectmap.following import watch
        try:return watch(root,a.interval,1 if a.once else a.cycles)
        except KeyboardInterrupt:return 0
    if a.cmd=='memory':
        from projectmap.memory import cli as memory_cli
        return memory_cli(root,a.entry,a.confirm)
    if a.cmd=='note':
        Journal(root).note(a.text)
        return 0
    if a.cmd=='setup':
        # Validate explicit wheel before writing any project settings.
        if (a.install_mcp or getattr(a,'uvx_from',None) is not None or (a.agent_guide and not PORTABLE)):
            settings(root,a)
        setup(root,a)
    journal = Journal(root,a.codex)
    if a.cmd=='sync' and not a.codex:
        raise ValueError('Для импорта нужен --codex')
    if a.codex:
        count = journal.sync()
        if a.cmd!='mcp':
            print('Импортировано сообщений',count)
    if a.cmd=='sync':
        return 0
    cfg = load_config_public(root) if a.cmd in ('call','mcp') else load_config(root)
    graph = root/cfg.graph
    for path in (graph,root/(cfg.map_files or ['docs/PROJECT-MAP.md'])[0],root/'.projectmap/out/map.html'):
        if not path.resolve().is_relative_to(root):
            raise ValueError('Выход за корень проекта')
    if a.cmd in ('setup','update'):
        from projectmap.freshness import update
        return update(root,full=getattr(a,'full',False))
    if a.cmd=='verify':
        from projectmap.freshness import verify
        result = verify(root,complete=a.complete)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return int(not result['ok'])
    if a.cmd=='bsl-sync':
        from projectmap.bsl_bridge import snapshot
        from projectmap.mcp_server import Graph
        from projectmap.freshness import verify
        if not verify(root)['ok']:
            raise ValueError('Перед сверкой обновите карту')
        ports={'atlas':a.atlas_port,'serena':a.serena_port}
        print(json.dumps(snapshot(Graph(root,graph),a.plan,a.name,ports),ensure_ascii=False))
        return 0
    if a.cmd=='compare':
        from projectmap.comparison import compare
        result = compare(root,a.suite,a.reference,a.candidate)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return int(not result['ok'])
    from projectmap.portable import configure
    server = configure(root,journal if a.codex or a.history else None)
    if a.cmd=='mcp':
        if a.lean:
            from projectmap.brief import LEAN
            server.TOOLS=[row for row in server.TOOLS if row[0] in LEAN]
            server.HANDLERS={k:v for k,v in server.HANDLERS.items() if k in LEAN}
            server.INSTRUCTIONS+=' Краткий каталог. Для прочих действий откройте полный MCP или map.cmd call.'
        if a.compact_source:
            from projectmap.compact_source import enable
            enable(server)
        return server.serve(root,graph,compact_catalog=a.compact_catalog)
    args = json.loads(a.args)
    if not isinstance(args,dict):
        raise ValueError('Ожидается объект JSON')
    for key in ('query','queries','profile','journey','target','mode','max_tokens','limit','depth','compact','model',
                'paths','task','summary','next','source','reason','as_of','subject','offset','since','focus','radius','session','at','receiver'):
        if getattr(a,key) is not None:
            args[key] = getattr(a,key)
    workflow = getattr(server.HANDLERS.get(a.tool), 'workflow_read', False)
    if a.save and not workflow:
        raise ValueError('Сохранение доступно только для журнала работы')
    if a.tool == 'regression_plan' and not graph.is_file():
        raise ValueError('Нет исходной карты для сравнения. Выполните update на базовой версии.')
    from projectmap.freshness import PRIMARY_PENDING,local
    if a.tool not in server.HANDLERS:
        raise ValueError('Доступны '+', '.join(server.HANDLERS))
    schema = next(s['inputSchema'] for s in server.tool_schemas() if s['name']==a.tool)
    if not server.valid_arguments(args,schema):
        raise ValueError('Проверьте параметры инструмента '+a.tool)
    if a.tool == 'verify_map':
        from projectmap.freshness import verify_public
        result = verify_public(root,complete=args.get('complete',False))
        print(json.dumps(result,ensure_ascii=False))
        return int(not result['ok'])
    if local(root,PRIMARY_PENDING).is_file():raise ValueError('Primary update is incomplete; retry update first.')
    from projectmap.scope import guard_call
    handler = server.HANDLERS[a.tool]
    def invoke():
        if getattr(handler,'independent_read',False):
            return handler(server.Graph(root,graph,lazy=True),args)
        if workflow:
            from projectmap.workflow import dispatch
            g = server.Graph(root,graph,lazy=True)
            return g.guarded(lambda g,a_args: dispatch(a.tool,g,a_args,save=a.save),args,workflow=True)
        g = server.Graph(root,graph)
        return g.guarded(handler,args)
    print(guard_call(root,a.tool,args,handler,invoke))
    return 0

def entrypoint():
    for stream in (sys.stdin,sys.stdout,sys.stderr):
        try:
            stream.reconfigure(encoding='utf8',errors='replace')
        except (AttributeError,ValueError):
            pass
    try:
        return main(sys.argv[1:])
    except (ValueError,OSError,KeyError) as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except Exception as exc:
        # Owner-local commands keep normal diagnostics; only public tool
        # invocation suppresses YAML parser excerpts on a concurrent edit.
        from yaml import YAMLError
        if isinstance(exc,YAMLError) and len(sys.argv)>1 and sys.argv[1] in ('call','mcp'):
            print(PUBLIC_CONFIG_ERROR,file=sys.stderr)
            return 2
        raise

if __name__=='__main__':
    sys.exit(entrypoint())
