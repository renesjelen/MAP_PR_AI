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
from . import row_annotations as annotations

WORKFLOW = '.projectmap/workflow.json'
MEMORY = '.projectmap/memory.json'
MODEL = '.projectmap/release.json'
RECEIPT = '.projectmap/out/verified.json'
HTML = '.projectmap/out/map.html'
ATLAS = '.projectmap/out/knowledge-atlas.md'
PRIMARY_PENDING = '.projectmap/private-sessions/primary-transaction/pending.json'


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
    from .scope import authority
    scope=authority(root)
    controls=(CONFIG_PATH,MODEL,".projectmap/adapters.json",WORKFLOW,MEMORY)
    result={str(p).replace('\\','/'): digest_or_none(local(root,p)) if scope is None or str(p).replace('\\','/') in {str(CONFIG_PATH).replace('\\','/'),MODEL,*scope.pins} else None for p in controls}
    adoption=digest_or_none(local(root,annotations.ADOPTION))
    if adoption is not None:result[annotations.ADOPTION]=adoption
    return result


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
        from .atomic_replace import replace
        replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def differences(root, graph, cfg):
    from .scope import _public_stamp, ERROR as SCOPE_ERROR
    public=_public_stamp(root)
    scope=public[1]
    if getattr(cfg,"scope_paths",None) is not None and (scope is None or frozenset(scope.pins)!=cfg.scope_paths):
        raise ValueError(SCOPE_ERROR)
    old = {n['path']: n for n in graph['nodes'] if n['kind'] == 'file'}
    now = {p for p in tracked_files(root, config=cfg)}
    if _public_stamp(root)!=public:raise ValueError(SCOPE_ERROR)
    result = {'added': sorted(now - old.keys()), 'removed': sorted(old.keys() - now),
              'modified': [], 'unverified': [], 'configuration': []}
    for path in sorted(now & old.keys()):
        if scope is not None and (_public_stamp(root)!=public or path not in scope.pins):raise ValueError(SCOPE_ERROR)
        expected = old[path].get('content_sha256')
        if not expected:
            result['unverified'].append(path)
        elif digest_or_none(local(root, path)) != expected:
            result['modified'].append(path)
        if scope is not None and _public_stamp(root)!=public:raise ValueError(SCOPE_ERROR)
    original = graph.get('source', {}).get('metadata', {})
    for path, digest in metadata(root).items():
        if original.get(path) != digest:
            result['configuration'].append(path)
    if _public_stamp(root)!=public:raise ValueError(SCOPE_ERROR)
    return result


def outputs(root, cfg):
    files = (cfg.graph, (cfg.map_files or ['docs/PROJECT-MAP.md'])[0], HTML, ATLAS, annotations.LEDGER)
    from .scope import authority
    from .scope_records import STORE
    if authority(root,cfg) is not None or local(root,STORE).is_file():
        files += (STORE,)
    return {str(p): digest_or_none(local(root, p)) for p in files}


def receipt(root, cfg, artifacts):
    result = {'version': __version__, 'artifacts': artifacts, 'metadata': metadata(root)}
    from .scope import authority, stamp
    scope = authority(root,cfg)
    if scope is not None:
        result['authority'] = stamp(scope)
    return result


def _ignored_root(root, cfg):
    """A parent repository can hide an entire project from git ls-files."""
    import subprocess
    try:
        ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--", "."],
                                 stdin=subprocess.DEVNULL,capture_output=True,timeout=12).returncode == 0
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Git ignore check timed out; retry after verifying local Git access.') from exc
    except OSError:
        return False
    return ignored and not tracked_files(root, config=cfg)


_EMPTY = "Git исключил весь каталог проекта. Проверьте корень и правила .gitignore родительского репозитория."


def verify(root, *, complete=False, seal=False, seal_writer=None):
    """No implicit writes on verification. Only the update path can issue a receipt."""
    root = root.resolve()
    if not seal and local(root,PRIMARY_PENDING).is_file():
        return {'ok':False,'errors':['Primary update is incomplete; retry update first.']}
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
    from .scope import authority, stamp, config as scoped_config
    scope = authority(root,cfg)
    cfg = scoped_config(root,cfg)
    if scope is not None:
        files = {n['path']:n.get('content_sha256') for n in graph['nodes'] if n['kind']=='file'}
        if graph.get('source',{}).get('authority') != stamp(scope) or files != scope.pins:
            return {'ok':False,'errors':['Active graph authority or pinned inventory changed; update first.']}
    problems.extend(p.message for p in validate_graph(graph) if p.severity == 'error')
    if not graph.get("source", {}).get("files") and _ignored_root(root, cfg):
        problems.append(_EMPTY)
    changes = differences(root, graph, cfg)
    from .grammars import cache_fingerprints
    parser_languages=[n.get('analysis',{}).get('language') for n in graph['nodes'] if n['kind']=='file']
    current_parsers=cache_fingerprints(root,parser_languages)
    saved_parsers=graph.get('source',{}).get('parser_fingerprints')
    parser_state='unrecorded' if saved_parsers is None and current_parsers else 'current' if saved_parsers is None or saved_parsers==current_parsers else 'changed'
    if any(h=='unreadable' for items in current_parsers.values() for _,h in items):
        parser_state='unverified';problems.append('Local grammar cache cannot be verified; repair cache before update.')
    if parser_state=='changed':problems.append('Local grammar cache changed since index; update first.')
    if any(changes.values()):
        problems.append('Состав или содержимое проекта изменились после индексации')
    local_annotation_coverage=None
    try:
        saved_annotations=annotations.load(local(root,annotations.LEDGER))
        if scope is not None:
            from .scope_records import STORE,load as load_scope_proofs, project
            history=load_scope_proofs(local(root,STORE))
            visible_annotations,expected_history=project(root,graph,cfg,saved_annotations,history)
            if expected_history!=history:problems.append('Scoped annotation proof history incomplete')
        else:
            from .scope_records import STORE,load as load_scope_proofs
            if local(root,STORE).is_file():load_scope_proofs(local(root,STORE))
            visible_annotations=annotations.visible(saved_annotations,graph,cfg,root,annotations.active_profile_pins(root,graph))
        if graph.get("row_annotations")!=visible_annotations:problems.append("Annotation ledger/graph mismatch")
        else:
            # Whole-project verification counts locally authorized proven notes
            # even if inactive release rows are withheld from public rendering.
            from .scaffold import annotation_coverage
            if scope is None:
                local_annotation_coverage=annotation_coverage(graph,cfg,annotations.visible(saved_annotations,graph,cfg,root))
    except (ValueError,OSError,KeyError,TypeError) as exc:problems.append("Annotation ledger: "+str(exc))
    md = local(root, (cfg.map_files or ['docs/PROJECT-MAP.md'])[0])
    old = md.read_text(encoding='utf8')
    fresh, summary = render_document(graph, cfg, None if scope is not None else old, title=cfg.title or root.name)
    if fresh != old:
        problems.append('Markdown расходится с графом')
    public_unfinished=summary['unfinished']
    if local_annotation_coverage is not None:
        summary['unfinished']=local_annotation_coverage
    if complete and summary['unfinished']:
        problems.append('Остались незавершённые описания')
    if graph.get('source', {}).get('version') != __version__:
        problems.append('Требуется индекс текущей версии')
    if scope is None and (local(root, WORKFLOW).is_file() or local(root, MEMORY).exists()):
        from .workflow import policy
        try:
            policy(root)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            problems.append(f'Правила проекта: {exc}')
    profiles = []
    if local(root, MODEL).is_file():
        from .release import read_model
        try:
            declaration=read_model(root,graph)
            profiles=[declaration['active']] if scope is not None else sorted(declaration['profiles'])
        except (ValueError, KeyError, TypeError, OSError) as exc:
            problems.append(f'Профиль: {exc}')
            # A failed transactional update restores the previous graph. Keep
            # the validation error of the current manifest diagnosable without
            # publishing an invalid graph or treating the old graph as current.
            if MODEL in changes.get('configuration',[]) and not any(changes.get(k) for k in ('added','removed','unverified')) and set(changes.get('modified',[])) <= {MODEL}:
                diagnostic=dict(graph,source=dict(graph['source'],metadata=metadata(root)))
                try:read_model(root,diagnostic,check_disk=True)
                except (ValueError,KeyError,TypeError,OSError) as detail:problems.append(f'Профиль: {detail}')
    if outputs(root, cfg) != before:
        problems.append('Артефакты изменились во время проверки')
    path = local(root, RECEIPT)
    expected = receipt(root, cfg, before)
    if seal:
        if not problems:
            (seal_writer or atomic_text)(path, json.dumps(expected, ensure_ascii=False, indent=2) + '\n')
    else:
        try:
            saved = json.loads(path.read_text(encoding='utf8'))
        except (ValueError, OSError):
            saved = None
        if saved != expected:
            problems.append('Нет согласованной записи о сборке графа, Markdown и HTML. Запустите update')
    from .adapter_web import http_review
    parse_errors=[n.get('analysis',{}).get('error') for n in graph['nodes'] if n['kind']=='file' and n.get('analysis',{}).get('error')]
    missing_grammars=sum(isinstance(e,str) and e.startswith('Grammar unavailable offline:') for e in parse_errors)
    grammar_errors=sum(isinstance(e,str) and e.startswith(('Grammar unavailable offline:','Grammar unavailable:','нет грамматики ')) for e in parse_errors)
    parsing={'status':'partial' if parse_errors else 'no_reported_errors','files_with_errors':len(parse_errors),'grammar_errors':grammar_errors,'missing_offline_grammars':missing_grammars,'cache_signature':parser_state}
    if grammar_errors or parser_state!='current':parsing['next']='Prepare the required local grammar cache and retry update; current file inventory is not full semantic coverage.'
    from .knowledge_tools import revision
    now=revision(root)
    indexed=graph['source'].get('git_head')
    state='unknown' if not now or not indexed else 'same' if now==indexed else 'different'
    return {'revision':dict(current=now,indexed=indexed,status=state),
            'ok': not problems, 'version': __version__, 'files': graph['source']['files'],
            'http_review': http_review(graph), 'parsing': parsing,
             'rows': summary['rows'], 'unfinished': summary['unfinished'],
            'public_unfinished': public_unfinished, 'profiles': profiles,
            'changes': changes, 'errors': problems}


def verify_public(root, *, complete=False, profile=None):
    """MCP-safe verification: no private whole-project coverage or hidden paths."""
    root=root.resolve()
    from .config import load_config_public, PUBLIC_CONFIG_EXCEPTIONS
    try:
        cfg=load_config_public(root)
        scoped=local(root,MODEL).exists()
        graph_path=local(root,cfg.graph)
        before=digest_or_none(graph_path)
        check=verify(root,complete=False)
        if not check.get("ok") or before is None:
            # Even without an explicit profile/config ignore, local diagnostics
            # can quote private paths or arbitrary malformed workflow keys.
            return dict(ok=False,version=__version__,verification_scope="public",rows=None,unfinished=None,
                        stale_inputs=any(check.get("changes",{}).values()),
                        errors=["Public verification failed; run local verify for details"])
        if not scoped:
            # A healthy cfg-filtered graph is the authorized public workspace.
            # Keep its ordinary current metrics, never local authored totals.
            result=dict(check)
            result["unfinished"]=check.get("public_unfinished",check.get("unfinished"))
            result.pop("public_unfinished",None)
            result["verification_scope"]="public"
            if complete and result.get("unfinished"):
                result["ok"]=False
                result["errors"]=result.get("errors",[])+["Public descriptions are incomplete"]
            return result
        # Scope-safe fields only; raw differences, profile errors, HTTP
        # examples and whole-project totals can name excluded release files.
        result=dict(ok=check["ok"],version=__version__,verification_scope="public",
                    rows=None,unfinished=None,errors=[])
        if not check["ok"] or before is None:
            result["ok"]=False
            result["errors"]=["Public verification failed; run local verify for details"]
            return result
        graph=load_graph(graph_path)
        if digest_or_none(graph_path)!=before:
            raise ValueError("Graph changed")
        if local(root,MODEL).exists():
            from .release import read_model
            model=read_model(root,graph)
            active=model["active"]
            result["verification_scope"]="active-profile-public"
            if profile is not None and profile!=active:
                if complete:
                    result["ok"]=False
                    result["errors"]=["Public coverage is available only for the active profile"]
                return result
            coverage=annotations.public_coverage(graph,cfg,model["profiles"][active]["pins"])
            result.update(coverage)
            result['parsing']=check['parsing']
            if complete and (coverage["unfinished"] or coverage["scope_unresolved"]):
                result["ok"]=False
                result["errors"]=["Public descriptions or row scope are incomplete"]
        else:
            result["rows"]=check.get("rows")
            result["unfinished"]=check.get("public_unfinished")
            if complete and result["unfinished"]:
                result["ok"]=False
                result["errors"]=["Public descriptions are incomplete"]
        if digest_or_none(graph_path)!=before:
            raise ValueError("Graph changed")
        return result
    except PUBLIC_CONFIG_EXCEPTIONS:
        return dict(ok=False,version=__version__,verification_scope="public",rows=None,unfinished=None,
                    errors=["Public verification failed; run local verify for details"])


def update(root, *, full=False):
    from .primary_update import update as publish
    return publish(root,full=full)
