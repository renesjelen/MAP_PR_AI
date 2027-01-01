"""Командная строка projectmap: `projectmap <команда>`.

Реализованы все команды: `version`, `init`, `index`, `graph`, `check`, `export`, `serve`, `map`, `hooks`, `mcp` (и служебная `hook` для git); остальные команды объявлены, чтобы интерфейс был виден с первого дня, и отвечают,
на каком этапе плана они появятся (код выхода 2).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from projectmap import __version__
from projectmap.atlas import render_atlas
from projectmap.build import build_graph, graph_stats
from projectmap.config import Config, load_config
from projectmap.context import ProjectContext, load_graph
from projectmap.coverage import render_markdown, render_text
from projectmap.export import FORMATS, render
from projectmap.metrics import MetricsOptions, enrich
from projectmap.probes import PROBES, run_probes
from projectmap.schema import validate_graph
from projectmap.view import build_view

# команда -> (что делает, этап плана, на котором появится); все команды реализованы, словарь оставлен для будущих
PLANNED: dict[str, tuple[str, int]] = {}
COMMANDS = PLANNED  # совместимость: объявленные, но ещё не реализованные команды


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=".", help="корень проекта (по умолчанию текущий каталог)")
    parser.add_argument("--config", default="", help="конфиг (по умолчанию .projectmap/config.yaml)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="projectmap", description="Карта любого проекта: граф, метрики, проверка полноты.")
    sub = parser.add_subparsers(dest="command", metavar="команда")
    sub.add_parser("version", help="показать версию")
    for name, about in (("index", "разобрать проект и построить граф с метриками"),
                        ("graph", "то же, что index, плюс атлас графа (Markdown) рядом с графом")):
        command = sub.add_parser(name, help=about)
        _common(command)
        command.add_argument("--output", default="", help="куда записать граф (json); по умолчанию из конфига")
        command.add_argument("--no-metrics", action="store_true", help="без метрик (группы, fan-in/out, правки)")
        command.add_argument("--history-limit", type=int, default=500, help="сколько последних коммитов читать из git")
    check = sub.add_parser("check", help="охват карты по слоям: что есть в проекте и сколько из этого в графе")
    _common(check)
    check.add_argument("--graph", default="", help="граф (json); по умолчанию из конфига")
    check.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    check.add_argument("--output", default="", help="записать отчёт в файл вместо вывода на экран")
    check.add_argument("--only", action="append", default=[], choices=sorted(PROBES), help="только эти пробы")
    check.add_argument("--strict", action="store_true", help="код выхода 1, если охват ниже цели")
    init = sub.add_parser("init", help="определить стек проекта, создать .projectmap/config.yaml и правила .gitignore")
    _common(init)
    init.add_argument("--force", action="store_true", help="перезаписать существующий конфиг")
    init.add_argument("--hooks", action="store_true", help="сразу поставить git-хуки")
    scaffold = sub.add_parser("map", help="создать или обновить документ карты (Markdown) по графу: роуты, таблицы, настройки, модули")
    _common(scaffold)
    scaffold.add_argument("--graph", default="", help="готовый граф (json); по умолчанию из конфига, а если его нет — строится заново")
    scaffold.add_argument("--output", default="", help="файл карты; по умолчанию первый из `map.files` конфига или docs/PROJECT-MAP.md")
    scaffold.add_argument("--check", action="store_true", help="ничего не писать; код выхода 1, если документ отстаёт от графа")
    scaffold.add_argument("--runtime-evidence", action="store_true", help="Read-only live runtime evidence projection (JSON); does not update the canonical map")
    status = sub.add_parser("enrichment-status", help="Read-only annotation/cache progress; no model requests")
    location = status.add_mutually_exclusive_group()
    location.add_argument("--root", default="")
    location.add_argument("--workspace", default="", help="Inspect Git repositories in immediate subdirectories")
    status.add_argument("--exact", action="store_true", help="Validate saved source and prompt fingerprints; no model requests")
    resume = sub.add_parser("enrich", help="Resume missing model annotations on a verified graph without rebuilding it")
    resume.add_argument("--root", required=True)
    resume.add_argument("--max-items", type=int, help="Maximum newly requested symbol descriptions across all stages (retries may add requests)")
    resume.add_argument("--order", choices=("core-first","graph"), default="core-first", help="Path-based priority only; no graph exclusions")
    coverage_import = sub.add_parser("coverage-import", help="Explicitly import a digest-pinned normalized test-run artifact")
    _common(coverage_import)
    coverage_import.add_argument("--artifact", required=True)
    coverage_import.add_argument("--sha256", required=True)
    coverage_import.add_argument("--manifest", required=True)
    hooks = sub.add_parser("hooks", help="git-хуки: личные данные в коммите и карта вместе с кодом")
    _common(hooks)
    hooks.add_argument("action", choices=["install", "uninstall", "status"])
    hooks.add_argument("--force", action="store_true", help="заменить чужой хук (он сохранится и будет выполняться после нашего)")
    hook = sub.add_parser("hook", help="служебная: вызов проверок из git-хуков")
    _common(hook)
    hook.add_argument("name")
    hook.add_argument("hook_args", nargs="*")
    mcp = sub.add_parser("mcp", help="MCP-сервер карты для ИИ-агентов (stdio, только чтение)")
    _common(mcp)
    mcp.add_argument("--graph", default="", help="граф (json); по умолчанию из конфига")
    mcp.add_argument("--print-config", action="store_true", help="напечатать фрагмент .mcp.json для подключения и выйти")
    export = sub.add_parser("export", help="выгрузить карту: HTML-просмотрщик одним файлом, json, GraphML, DOT")
    _common(export)
    export.add_argument("--format", choices=FORMATS, default="html")
    export.add_argument("--graph", default="", help="готовый граф (json); по умолчанию из конфига, а если его нет — строится заново")
    export.add_argument("--output", default="", help="файл результата; по умолчанию .projectmap/out/map.<формат>")
    serve = sub.add_parser("serve", help="собрать просмотрщик и открыть его в браузере по адресу на этом компьютере")
    _common(serve)
    serve.add_argument("--graph", default="", help="готовый граф (json); по умолчанию из конфига, а если его нет — строится заново")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-open", action="store_true", help="не открывать браузер")
    chat = sub.add_parser("chat", help="чат-сессии: импорт транскриптов в chat/ и список сессий")
    _common(chat)
    chat_sub = chat.add_subparsers(dest="chat_command", metavar="операция")
    chat_add = chat_sub.add_parser("add", help="импортировать транскрипт (jsonl/md/txt) как сессию в chat/ проекта")
    chat_add.add_argument("files", nargs="+", help="файлы транскриптов")
    chat_add.add_argument("--title", default="", help="название сессии (для md/txt)")
    chat_sub.add_parser("list", help="список сессий в chat/")
    for name, (about, stage) in PLANNED.items():
        sub.add_parser(name, help=f"{about} (этап {stage} плана, пока не реализовано)")
    return parser


def _load(args: argparse.Namespace) -> tuple[Path, Config]:
    root = Path(args.root).resolve()
    return root, load_config(root, Path(args.config) if args.config else None)


def build_and_write(root: Path, config: Config, output: Path, *, metrics: bool = True, history_limit: int = 500) -> dict:
    """Построить граф (с метриками) и записать его в файл; возвращает граф."""
    from .scope import authority
    if authority(root,config) is not None:
        raise ValueError('Scoped graph requires sealed transactional update')
    from .schema import protect_existing_graph
    protect_existing_graph(output)
    graph = build_graph(root, config, history_limit=history_limit)
    if metrics:
        enrich(graph, MetricsOptions(**config.metrics))
        graph["stats"] = graph_stats(graph)  # метрики добавили рёбра co_changes
    from .cancellation import checkpoint
    checkpoint()
    output.parent.mkdir(parents=True, exist_ok=True)
    from .freshness import atomic_text
    atomic_text(output, json.dumps(graph, ensure_ascii=False))
    if config.description_model and config.description_paths:
        from projectmap.descriptions import refresh
        from projectmap.mcp_server import Graph
        g = Graph(root, output)
        if config.description_paths == ["auto"]:
            config.description_paths = sorted({n["path"] for n in g.nodes.values() if n["kind"] == "symbol" and n.get("span")})
        refresh(g, config)
    return graph


def run_index(args: argparse.Namespace, *, atlas: bool) -> int:
    root, config = _load(args)
    from .scope import authority
    if authority(root,config) is not None:
        from .freshness import update
        if args.output or args.config:
            raise ValueError('Scoped index requires canonical configuration and output')
        return update(root,full=True)
    output = Path(args.output) if args.output else root / config.graph
    started = time.time()
    graph = build_and_write(root, config, output, metrics=not args.no_metrics, history_limit=args.history_limit)
    stats = graph["stats"]
    print(f"узлов: {stats['nodes']}  рёбер: {stats['edges']}  за {time.time() - started:.1f} с")
    print("узлы: " + ", ".join(f"{kind} {count}" for kind, count in stats["by_kind"].items()))
    for note in graph["notes"]:
        print("  " + note)
    if graph.get("metrics"):
        metrics = graph["metrics"]
        print(f"метрики: групп {len(metrics['communities'])}, модулярность {metrics['modularity']}, "
              f"согласие с подсистемами {metrics['agreement_with_groups']}, хабов {len(metrics['hubs'])}")
    problems = [p for p in validate_graph(graph) if p.severity == "error"]
    for problem in problems[:5]:
        print(f"! граф: {problem.message}", file=sys.stderr)
    print(f"записано: {output}")
    if atlas:
        atlas_path = output.with_name("atlas.md")
        from .freshness import atomic_text
        atomic_text(atlas_path,render_atlas(graph))
        print(f"записано: {atlas_path}")
    return 1 if problems else 0


def run_map_command(args: argparse.Namespace) -> int:
    from projectmap.freshness import PRIMARY_PENDING, local, verify, update
    from projectmap.config import CONFIG_PATH
    root = Path(args.root).resolve()
    # Transactional update/receipt use the canonical configuration; do not
    # silently accept an alternate configuration whose scope would be ignored.
    config = load_config(root)
    if args.config and Path(args.config).absolute() != local(root, CONFIG_PATH):
        alternate = Path(args.config).absolute()
        if (not args.output or not alternate.is_file() or alternate.resolve() != alternate or
                load_config(root, alternate) != config):
            raise ValueError("map requires the canonical project configuration; alternate --config with divergent scope or primary output is unsupported")
    if local(root, PRIMARY_PENDING).is_file():
        raise ValueError("Primary update is incomplete; retry update first.")
    if not args.graph and not args.output:
        if args.check:
            ok = verify(root).get("ok", False)
            print("\u043a\u0430\u0440\u0442\u0430 \u0430\u043a\u0442\u0443\u0430\u043b\u044c\u043d\u0430" if ok else "\u043a\u0430\u0440\u0442\u0430 \u043e\u0442\u0441\u0442\u0430\u0451\u0442 \u043e\u0442 \u0433\u0440\u0430\u0444\u0430")
            return 0 if ok else 1
        return update(root)
    # An explicit export is a copy of the sealed map, never a renderer of
    # arbitrary unverified graph bytes or of hand-written destination content.
    from projectmap.following import exclusive
    from projectmap.primary_update import LOCK
    from projectmap.freshness import digest_or_none
    import os
    import tempfile
    graph = local(root, config.graph)
    primary = local(root, (config.map_files or ["docs/PROJECT-MAP.md"])[0])
    if args.graph and Path(args.graph).absolute() != graph:
        raise ValueError("Explicit graph must be the current canonical graph")
    if not args.output:
        raise ValueError("Explicit graph requires --output; use update for the primary map")
    target = Path(args.output).absolute()
    # Keep exports inside the reserved output directory so they cannot mutate
    # the indexed source inventory, receipt, config or private annotation ledger.
    out_dir = local(root, ".projectmap/out")
    if (target.parent != out_dir or target.resolve() != target or
            target.suffix.lower() != ".md" or target in {primary, local(root, ".projectmap/out/knowledge-atlas.md")} or
            target.name.casefold() in {"knowledge-atlas.md", primary.name.casefold()}):
        raise ValueError("Explicit output must be a distinct Markdown file directly in .projectmap/out")
    with exclusive(root, lock_path=LOCK):
        if not verify(root).get("ok", False):
            raise ValueError("Current canonical graph/map receipt is stale; update first")
        raw = primary.read_bytes()
        digest = digest_or_none(primary)
        def current():
            return digest_or_none(primary) == digest and verify(root).get("ok", False)
        if not current():
            raise ValueError("Scope changed; update first")
        if target.exists():
            if not target.is_file() or target.read_bytes() != raw:
                if args.check:
                    return 1
                raise ValueError("Explicit output already exists and differs; refusing overwrite")
            return 0
        if args.check:
            return 1
        with tempfile.NamedTemporaryFile(dir=out_dir, delete=False) as temp:
            temporary = Path(temp.name)
            temp.write(raw)
        try:
            if not current():
                raise ValueError("Scope changed; update first")
            # Atomic create without replacing an existing destination.
            os.link(temporary, target)
            if not current():
                if target.is_file() and target.read_bytes() == raw:
                    target.unlink()
                raise ValueError("Scope changed during export; retry update")
        finally:
            temporary.unlink(missing_ok=True)
    return 0

def run_init_command(args: argparse.Namespace) -> int:
    from projectmap.hooks import install
    from projectmap.init import run_init

    root = Path(args.root).resolve()
    code, messages = run_init(root, force=args.force)
    for message in messages:
        print(message)
    if code == 0 and args.hooks:
        for name, state in install(root).items():
            print(f"хук {name}: {state}")
    if code == 0:
        print("дальше: projectmap index → projectmap check → projectmap export (или projectmap serve)")
    return code


def run_hooks_command(args: argparse.Namespace) -> int:
    from projectmap import hooks

    root = Path(args.root).resolve()
    try:
        result = {"install": lambda: hooks.install(root, force=args.force), "uninstall": lambda: hooks.uninstall(root), "status": lambda: hooks.status(root)}[args.action]()
    except RuntimeError as exc:
        print(f"projectmap hooks: {exc}", file=sys.stderr)
        return 2
    for name, state in result.items():
        print(f"{name}: {state}")
    return 1 if any(str(s).startswith("skipped") for s in result.values()) else 0


def run_mcp_command(args: argparse.Namespace) -> int:
    from projectmap import mcp_server

    root, config = _load(args)
    if args.print_config:
        print(json.dumps(mcp_server.client_config(root), ensure_ascii=False, indent=2))
        return 0
    return mcp_server.serve(root, Path(args.graph) if args.graph else root / config.graph)


def _view_of(args: argparse.Namespace) -> tuple[Path, dict]:
    """Данные просмотрщика по готовому графу (или по свежему, если графа ещё нет)."""
    root, config = _load(args)
    graph_path = Path(args.graph) if args.graph else root / config.graph
    from projectmap.mcp_server import Graph
    from projectmap.freshness import local, PRIMARY_PENDING
    if local(root,PRIMARY_PENDING).is_file():raise ValueError('Primary update is incomplete; retry update first.')
    g=Graph(root,graph_path)
    before=g.scope_stamp()
    view=build_view(g.data,title=config.title or root.name,ide=config.ide,root=root.as_posix())
    if before!=g.scope_stamp():raise ValueError('Access scope changed; update the map before export.')
    return root,view


def run_export(args: argparse.Namespace) -> int:
    root, view = _view_of(args)
    output = Path(args.output) if args.output else root / ".projectmap" / "out" / f"map.{args.format}"
    from .scope import authority
    from .freshness import verify_public
    scope=authority(root)
    if scope is not None:
        output=output.absolute()
        if output.parent != root/'.projectmap/out' or output.resolve()!=output or output.name=='map.html' or output.exists():
            raise ValueError('Scoped export requires a new reserved output file; use sealed map.html for HTML')
        if not verify_public(root).get('ok') or authority(root)!=scope:
            raise ValueError('Active scope changed; update first')
    output.parent.mkdir(parents=True, exist_ok=True)
    from .freshness import atomic_text
    atomic_text(output, render(view, args.format))
    if scope is not None and (authority(root)!=scope or not verify_public(root).get('ok')):
        from .primary_update import quarantine_file
        quarantine_file(root,output)
        raise ValueError('Active scope changed during export')
    print(f"записано: {output} ({output.stat().st_size // 1024} КБ)")
    return 0


def run_serve(args: argparse.Namespace) -> int:
    import functools
    import http.server
    import webbrowser

    root, view = _view_of(args)
    output = root / ".projectmap" / "out" / "map.html"
    output.parent.mkdir(parents=True, exist_ok=True)
    from .scope import authority
    from .config import load_config_public
    from .freshness import verify_public
    scope=authority(root,load_config_public(root))
    if scope is None:
        output.write_text(render(view, "html"), encoding="utf-8", newline="")
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(output.parent))
    else:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != '/map.html':
                    self.send_error(404);return
                try:
                    if not verify_public(root).get('ok'):
                        raise ValueError('stale')
                    import hashlib
                    from .freshness import RECEIPT,local,HTML
                    sealed=local(root,RECEIPT).read_bytes()
                    data=output.read_bytes()
                    if (json.loads(sealed)['artifacts'][HTML]!=hashlib.sha256(data).hexdigest() or
                        local(root,RECEIPT).read_bytes()!=sealed or not verify_public(root).get('ok') or authority(root,load_config_public(root)) != scope):
                        raise ValueError('scope changed')
                except (OSError,ValueError,TypeError,KeyError):
                    self.send_error(409,'Scope changed; update and reopen');return
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)))
                self.end_headers();self.wfile.write(data)
        handler=Handler
    handler.log_message = lambda *a, **k: None  # type: ignore[attr-defined]
    with http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        url = f"http://127.0.0.1:{args.port}/map.html"
        print(f"карта: {url} (остановить — Ctrl+C)")
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0


def run_chat_command(args: argparse.Namespace) -> int:
    from projectmap.adapter_chat import CHAT_DIR, dump_session, parse_session

    root = Path(args.root).resolve()
    chat_dir = root / CHAT_DIR
    if args.chat_command == "list":
        files = [f for f in sorted(chat_dir.glob("*")) if f.suffix in (".jsonl", ".md", ".txt")] if chat_dir.is_dir() else []
        if not files:
            print(f"сессий нет: {chat_dir} пуст или отсутствует")
            return 0
        for f in files:
            session = parse_session(f.read_text(encoding="utf-8"), title=f.stem)
            stamps = [m["ts"] for m in session["messages"] if m["ts"]]
            span = f"{min(stamps)[:16]} … {max(stamps)[:16]}" if stamps else "—"
            print(f"{f.name}  сообщений: {len(session['messages'])}  период: {span}  модель: {session['model'] or '—'}")
        return 0
    if args.chat_command == "add":
        chat_dir.mkdir(parents=True, exist_ok=True)
        for raw in args.files:
            src = Path(raw).expanduser().resolve()
            if not src.is_file():
                print(f"projectmap chat add: нет файла: {src}", file=sys.stderr)
                return 2
            session = parse_session(src.read_text(encoding="utf-8"), title=args.title or src.stem)
            dest = chat_dir / f"{src.stem}.jsonl"
            dest.write_text(dump_session(session), encoding="utf-8", newline="")
            print(f"записано: {dest} (сообщений: {len(session['messages'])})")
        return 0
    build_parser().print_help()
    return 2


def run_check(args: argparse.Namespace) -> int:
    root, config = _load(args)
    from .scope import authority
    if authority(root,config) is not None:
        from .freshness import verify_public
        if args.graph or args.config or args.output:
            raise ValueError('Scoped check requires canonical verified artifacts')
        result=verify_public(root)
        print(json.dumps(result,ensure_ascii=False))
        return 0 if result.get('ok') else 1
    graph_path = Path(args.graph) if args.graph else root / config.graph
    if not graph_path.is_file():
        print(f"projectmap check: графа нет: {graph_path} (постройте его командой `projectmap index`)", file=sys.stderr)
        return 2
    graph = load_graph(graph_path)
    errors = [p for p in validate_graph(graph) if p.severity == "error"]
    for problem in errors[:10]:
        print(f"! граф: {problem.message}", file=sys.stderr)
    report = run_probes(ProjectContext(root, graph, config), args.only or None)
    if args.format == "json":
        text = json.dumps(report.to_dict(), ensure_ascii=False, indent=1)
    elif args.format == "markdown":
        text = render_markdown(report)
    else:
        text = render_text(report)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8", newline="")
    else:
        print(text)
    return 1 if args.strict and (report.gaps() or errors) else 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    args = build_parser().parse_args(argv)
    if args.command == "version":
        print(f"projectmap {__version__}")
        return 0
    if args.command in ("enrichment-status","enrich"):
        from .enrichment import command
        return command(args)
    if args.command in ("index", "graph"):
        return run_index(args, atlas=args.command == "graph")
    if args.command == "chat":
        return run_chat_command(args)
    if args.command == "check":
        return run_check(args)
    if args.command == "init":
        return run_init_command(args)
    if args.command == "coverage-import" or (args.command == "map" and args.runtime_evidence):
        from .coverage_ledger import import_run, render_projection
        from .mcp_server import Graph
        from .config import load_config_public
        from .freshness import local
        import json
        root = Path(args.root).absolute()
        if args.config or (args.command == "map" and (args.graph or args.output or args.check)):
            raise ValueError("Runtime evidence uses canonical scope and read-only stdout projection")
        graph = Graph(root, local(root, load_config_public(root).graph), lazy=True)
        if not graph.path.is_file(): raise ValueError("Index project explicitly before runtime evidence")
        if args.command == "coverage-import":
            value = graph.guarded(lambda g, _: import_run(g, args.artifact, args.sha256, args.manifest), {})
            print(json.dumps(value))
        else: print(graph.guarded(lambda g, _: render_projection(g), {}))
        return 0
    if args.command == "map":
        return run_map_command(args)
    if args.command == "hooks":
        return run_hooks_command(args)
    if args.command == "hook":
        from projectmap.hooks import run_hook

        return run_hook(args.name, Path(args.root).resolve(), args.hook_args)
    if args.command == "mcp":
        return run_mcp_command(args)
    if args.command == "export":
        return run_export(args)
    if args.command == "serve":
        return run_serve(args)
    if args.command in PLANNED:
        about, stage = PLANNED[args.command]
        print(f"projectmap {args.command}: {about} — появится на этапе {stage} плана, пока не реализовано.", file=sys.stderr)
        return 2
    build_parser().print_help()
    return 0
