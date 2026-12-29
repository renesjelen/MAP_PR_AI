"""Content-based verification of an index, the generated Markdown and the HTML export."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from . import __version__
from .config import CONFIG_PATH, load_config
from .context import load_graph, tracked_files
from .scaffold import render_document
from .schema import validate_graph

WORKFLOW = '.projectmap/workflow.json'
MEMORY = '.projectmap/memory.json'
MODEL = '.projectmap/release.json'
RECEIPT = '.projectmap/out/verified.json'
HTML = '.projectmap/out/map.html'
ATLAS = '.projectmap/out/knowledge-atlas.md'


def sha(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def local(root, rel):
    target = root / rel
    if Path(rel).is_absolute() or '..' in Path(rel).parts or ':' in str(rel) or target.resolve() != target:
        raise ValueError(f'Требуется локальный путь без ссылок в проекте: {rel}')
    return target


def digest_or_none(path):
    return sha(path) if path.is_file() else None


def metadata(root):
    return {str(p).replace('\\', '/'): digest_or_none(local(root, p)) for p in (CONFIG_PATH, MODEL, ".projectmap/adapters.json", WORKFLOW, MEMORY)}


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', newline='', dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(text)
        except BaseException:
            out.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def differences(root, graph, cfg):
    old = {n['path']: n for n in graph['nodes'] if n['kind'] == 'file'}
    now = {p for p in tracked_files(root, config=cfg)}
    result = {'added': sorted(now - old.keys()), 'removed': sorted(old.keys() - now),
              'modified': [], 'unverified': [], 'configuration': []}
    for path in sorted(now & old.keys()):
        expected = old[path].get('content_sha256')
        if not expected:
            result['unverified'].append(path)
        elif digest_or_none(local(root, path)) != expected:
            result['modified'].append(path)
    original = graph.get('source', {}).get('metadata', {})
    for path, digest in metadata(root).items():
        if original.get(path) != digest:
            result['configuration'].append(path)
    return result


def outputs(root, cfg):
    files = (cfg.graph, (cfg.map_files or ['docs/PROJECT-MAP.md'])[0], HTML, ATLAS)
    return {str(p): digest_or_none(local(root, p)) for p in files}


def receipt(root, cfg, artifacts):
    return {'version': __version__, 'artifacts': artifacts, 'metadata': metadata(root)}


def verify(root, *, complete=False, seal=False):
    """No implicit writes on verification. Only the update path can issue a receipt."""
    root = root.resolve()
    cfg = load_config(root)
    before = outputs(root, cfg)
    problems = []
    missing = [k for k, v in before.items() if not v]
    if missing:
        return {'ok': False, 'errors': ['Нет артефакта: ' + p for p in missing]}
    try:
        graph = load_graph(local(root, cfg.graph))
        if not isinstance(graph, dict) or not all(isinstance(graph.get(k), list) for k in ('nodes','edges')):
            raise ValueError('Неверный формат графа')
    except (ValueError, OSError) as exc:
        return {'ok': False, 'errors': [f'Граф не читается: {exc}']}
    problems.extend(p.message for p in validate_graph(graph) if p.severity == 'error')
    changes = differences(root, graph, cfg)
    if any(changes.values()):
        problems.append('Состав или содержимое проекта изменились после индексации')
    md = local(root, (cfg.map_files or ['docs/PROJECT-MAP.md'])[0])
    old = md.read_text(encoding='utf8')
    fresh, summary = render_document(graph, cfg, old, title=cfg.title or root.name)
    if fresh != old:
        problems.append('Markdown расходится с графом')
    if complete and summary['unfinished']:
        problems.append('Остались незавершённые описания')
    if graph.get('source', {}).get('version') != __version__:
        problems.append('Требуется индекс текущей версии')
    if local(root, WORKFLOW).is_file() or local(root, MEMORY).exists():
        from .workflow import policy
        try:
            policy(root)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            problems.append(f'Правила проекта: {exc}')
    profiles = []
    if local(root, MODEL).is_file():
        from .release import read_model
        try:
            profiles = sorted(read_model(root, graph)['profiles'])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            problems.append(f'Профиль: {exc}')
    if outputs(root, cfg) != before:
        problems.append('Артефакты изменились во время проверки')
    path = local(root, RECEIPT)
    expected = receipt(root, cfg, before)
    if seal:
        if not problems:
            atomic_text(path, json.dumps(expected, ensure_ascii=False, indent=2) + '\n')
    else:
        try:
            saved = json.loads(path.read_text(encoding='utf8'))
        except (ValueError, OSError):
            saved = None
        if saved != expected:
            problems.append('Нет согласованной записи о сборке графа, Markdown и HTML. Запустите update')
    from .adapter_web import http_review
    from .knowledge_tools import revision
    now=revision(root)
    indexed=graph['source'].get('git_head')
    state='unknown' if not now or not indexed else 'same' if now==indexed else 'different'
    return {'revision':dict(current=now,indexed=indexed,status=state),
            'ok': not problems, 'version': __version__, 'files': graph['source']['files'],
            'http_review': http_review(graph),
            'rows': summary['rows'], 'unfinished': summary['unfinished'], 'profiles': profiles,
            'changes': changes, 'errors': problems}


def update(root):
    from . import cli
    cfg = load_config(root)
    md = local(root, (cfg.map_files or ['docs/PROJECT-MAP.md'])[0])
    if len(set((md,local(root,cfg.graph),local(root,HTML),local(root,ATLAS),local(root,RECEIPT))))!=5:
        raise ValueError('Конфликт имён для выходных файлов')
    # First creation of docs/ may itself change the subsystem table. Stop at a fixed point.
    for _ in range(4):
        old = digest_or_none(md)
        if cli.main(['index', '--root', str(root)]) or cli.main(['map', '--root', str(root)]):
            return 1
        if digest_or_none(md) == old:
            break
    else:
        raise ValueError('Карта не стабилизировалась за четыре прохода')
    graph_before = sha(local(root, cfg.graph))
    if cli.main(['export', '--root', str(root)]):
        return 1
    if sha(local(root, cfg.graph)) != graph_before:
        raise ValueError('Граф изменился во время экспорта')
    from .atlas import render_atlas
    atlas_path=local(root,ATLAS)
    if atlas_path in (local(root,cfg.graph),md,local(root,HTML)):
        raise ValueError('Конфликт имён для атласа')
    atomic_text(atlas_path,render_atlas(load_graph(local(root,cfg.graph))))
    if sha(local(root,cfg.graph)) != graph_before:
        raise ValueError('Граф изменился во время подготовки атласа')
    result = verify(root, seal=True)
    print(json.dumps(result, ensure_ascii=False))
    return int(not result['ok'])
