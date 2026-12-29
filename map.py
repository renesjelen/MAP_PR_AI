"""MAP_PR_AI portable CLI, Windows x64."""
import argparse
import json
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
os.environ['PROJECTMAP_GRAMMARS'] = str(HERE/'assets/grammars')
os.environ['TIKTOKEN_CACHE_DIR'] = str(HERE/'assets/tokenizer')
from projectmap import cli
from projectmap.config import CONFIG_PATH,load_config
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
    import numpy,networkx,tiktoken
    missing = set(grammar_ids())-downloaded(HERE)
    for lang in set(grammar_ids())-missing:
        parser_for(HERE,lang)
    exact = counter(HERE)('Hello world')==2
    print('Python',sys.version.split()[0],sys.executable,'o200k_base',exact,'missing grammars',sorted(missing))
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

def settings(root,a):
    args = ['-B','-X','utf8',(HERE/'map.py').as_posix(),'mcp','--root',root.as_posix()]
    if a.codex or a.history:
        args.append('--codex' if a.codex else '--history')
    data = dict(command=Path(sys.executable).as_posix(),args=args)
    toml = '[mcp_servers.map_pr_ai]\n'+''.join(k+' = '+json.dumps(v,ensure_ascii=False)+'\n' for k,v in data.items())+'startup_timeout_sec = 120\ntool_timeout_sec = 300\n'
    return toml,json.dumps({'mcpServers':{'map_pr_ai':data}},ensure_ascii=False,indent=2)

def install(root,a):
    path = root/'.codex/config.toml'
    if path.resolve()!=path:
        raise ValueError('Ссылка вместо конфига')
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
    config = root/CONFIG_PATH
    if not config.exists():
        result,lines = run_init(root)
        print(*lines,sep='\n')
        if result:
            raise ValueError('init failed')
    ensure_gitignore(root)
    if a.model:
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
            with guide.open('a',encoding='utf8') as f:
                f.write('\n<!-- MAP_PR_AI -->\n'+(HERE/'GUIDE.md').read_text(encoding='utf8').replace('{MAP}',str(HERE/'map.cmd')))
    if a.install_mcp:
        install(root,a)

def main(argv):
    cmds = 'setup memory update verify follow compare bsl-sync mcp mcp-config call measure sync note doctor selftest'.split()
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
        if name in ('doctor','selftest'):
            continue
        s.add_argument('--root',type=Path,required=True)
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
        if name=='mcp':
            s.add_argument('--lean',action='store_true',help='Ограниченный каталог навигации и контекста')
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
    if a.cmd=='doctor':
        return doctor(a.gpu)
    if a.cmd=='selftest':
        import pytest
        # The test projects must not inherit a parent repository's ignore rules.
        import tempfile
        tmp = str(Path(tempfile.gettempdir()).resolve())
        os.environ['GIT_CEILING_DIRECTORIES'] = os.pathsep.join(
            filter(None, [tmp, os.environ.get('GIT_CEILING_DIRECTORIES')]))
        os.environ.pop('PROJECTMAP_GRAMMARS')
        os.environ.pop('TIKTOKEN_CACHE_DIR')
        return pytest.main(['-q','-p','no:cacheprovider',str(HERE/'tests')])
    root = a.root.resolve(strict=True)
    if not root.is_dir() or HERE.is_relative_to(root):
        raise ValueError('Укажите отдельный каталог проекта')
    if a.cmd=='mcp-config':
        print(*settings(root,a),sep='\n')
        return 0
    for rel in ('.projectmap',CONFIG_PATH,'.projectmap/out','.gitignore'):
        if (root/rel).resolve()!=root/rel:
            raise ValueError('Ссылка вместо '+str(rel))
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
    cfg = load_config(root)
    graph = root/cfg.graph
    for path in (graph,root/(cfg.map_files or ['docs/PROJECT-MAP.md'])[0],root/'.projectmap/out/map.html'):
        if not path.resolve().is_relative_to(root):
            raise ValueError('Выход за корень проекта')
    if a.cmd in ('setup','update'):
        from projectmap.freshness import update
        return update(root)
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
        return server.serve(root,graph)
    args = json.loads(a.args)
    if not isinstance(args,dict):
        raise ValueError('Ожидается объект JSON')
    for key in ('query','queries','profile','journey','target','mode','max_tokens','limit','depth','compact','model',
                'paths','task','summary','next','source','reason','as_of','subject','offset','since','focus','radius','session','at'):
        if getattr(a,key) is not None:
            args[key] = getattr(a,key)
    workflow = getattr(server.HANDLERS.get(a.tool), 'workflow_read', False)
    if a.save and not workflow:
        raise ValueError('Сохранение доступно только для журнала работы')
    if a.tool == 'regression_plan' and not graph.is_file():
        raise ValueError('Нет исходной карты для сравнения. Выполните update на базовой версии.')
    if a.tool == 'verify_map':
        from projectmap.freshness import verify
        result = verify(root,complete=args.get('complete',False))
        print(json.dumps(result,ensure_ascii=False))
        return int(not result['ok'])
    if a.tool not in server.HANDLERS:
        raise ValueError('Доступны '+', '.join(server.HANDLERS))
    schema = next(s['inputSchema'] for s in server.tool_schemas() if s['name']==a.tool)
    if (any(k not in args for k in schema['required']) or
        any(not server._valid(v, schema['properties'].get(k, {})) for k,v in args.items())):
        raise ValueError('Проверьте параметры инструмента '+a.tool)
    if workflow:
        from projectmap.workflow import dispatch
        print(dispatch(a.tool, server.Graph(root,graph,lazy=True),args,save=a.save))
    else:
        print(server.HANDLERS[a.tool](server.Graph(root,graph),args))
    return 0

if __name__=='__main__':
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError,OSError,KeyError) as exc:
        sys.exit(str(exc))
