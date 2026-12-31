"""Independent, optional observer. The verified index is never an output here."""
import json
import os
import time
from contextlib import contextmanager
from . import __version__,worklog
from .config import load_config
from .context import load_graph
from .continuity import baseline,compact,delta,inputs
from .freshness import atomic_text,digest_or_none,local
from .release import require

from .knowledge_tools import revision

HOME='.projectmap/out/working/'

def _previous(root):
    try:
        path=local(root,HOME+'state.json')
        if not path.is_file() or path.stat().st_size>2000000:
            return {}
        data=json.loads(path.read_text('utf8'))
        if data.pop('checksum')==worklog.digest(data) and data.get('slot') in ('a','b'):
            return data
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        pass
    return {}

def current(root,now,index_digest):
    from .freshness import PRIMARY_PENDING
    if local(root,PRIMARY_PENDING).is_file():return dict(status='stale')
    state=local(root,HOME+'state.json')
    if not state.is_file():return dict(status='absent')
    try:
        require(state.stat().st_size<=2000000,'Размер записи')
        data=json.loads(state.read_text('utf8'))
        checksum=data.pop('checksum')
        require(checksum==worklog.digest(data) and data['schema']==1,'Повреждён чек рабочей карты')
        if (data['version']!=__version__ or data['inputs']!=worklog.digest(now)
                or data['base']!=index_digest or data.get('head')!=revision(root)):
            return dict(status='stale')
        require(data.get('slot') in ('a','b'),'Нет рабочей версии')
        folder=HOME+data['slot']+'/'
        for filename in ('map.html','graph.json'):
            actual=digest_or_none(local(root,folder+filename))
            require(actual and actual==data['outputs'][filename],'Рабочая карта не совпадает с чеком')
        return dict(status='current',html=folder+'map.html',graph=folder+'graph.json',
                    change_summary=data.get('change_summary'),changes=data['changes'],processes=data.get('processes'),behavior=data['behavior'],architecture=data.get('architecture'),verified_baseline=False)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return dict(status='invalid')

def preview(root):
    """Only serve the observer's graph if both its receipt and input files still match."""
    cfg=load_config(root)
    base=local(root,cfg.graph)
    key=digest_or_none(base)
    before=inputs(root,cfg)
    saved=current(root,before,key)
    require(saved['status']=='current',
            'Нет актуальной рабочей карты. Выполните follow --once, сохранив основание анализа.')
    path=local(root,saved['graph'])
    content=digest_or_none(path)
    graph=load_graph(path)
    require(baseline(graph)==before and graph['source'].get('working_preview') is True
            and current(root,before,key).get('graph')==saved['graph']
            and content==digest_or_none(path) and key==digest_or_none(base) and before==inputs(root,cfg),
            'Рабочая карта изменилась во время чтения')
    return graph

@contextmanager
def exclusive(root,*,lock_path=HOME+'observer.lock'):
    path=local(root,lock_path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a+b') as f:
        try:
            if os.name=='nt':
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('Уже выполняется сборка рабочей карты') from exc
        yield

def once(root, *, full=False):
    from .fact_cache import FactCache,git_paths
    from .freshness import _ignored_root, _EMPTY
    from .build import build_graph,graph_stats
    from .metrics import MetricsOptions,enrich
    from .schema import validate_graph
    from .view import build_view
    from .export import render_html
    from .behavior import compare
    from .architecture import overview
    root=root.resolve(strict=True)
    cfg=load_config(root)
    from .scope import authority
    if authority(root,cfg) is not None:
        raise ValueError('Scoped working observer is unavailable until an active receipt is produced')
    for rel in (cfg.graph,*cfg.map_files):
        require(not local(root,rel).is_relative_to(root/HOME),'Рабочий каталог занят основной картой')
    with exclusive(root):
        from .freshness import PRIMARY_PENDING
        require(not local(root,PRIMARY_PENDING).is_file(),'Primary update is incomplete; retry update first.')
        base=local(root,cfg.graph)
        key=digest_or_none(base)
        head=revision(root)
        priority=git_paths(root)
        before=inputs(root,cfg,priority)
        if not before['files'] and _ignored_root(root,cfg):
            raise ValueError(_EMPTY)
        saved=current(root,before,key)
        if not full and saved['status']=='current':
            return dict(saved,rebuilt=False,cache=dict(parsed=0,reused=0))
        previous=_previous(root)
        slot='b' if previous.get('slot')=='a' else 'a'
        folder=HOME+slot+'/'
        cache=None if full else FactCache(root,before,previous)
        old=load_graph(base) if key else {}
        # Never disclose paths from the prior verified graph after a visibility
        # narrowing. Diff/behavior/process summaries must start without that
        # previous graph even though its on-disk digest remains our base guard.
        from .freshness import CONFIG_PATH, MODEL
        from .config import private
        prior_meta=old.get('source',{}).get('metadata',{})
        hidden=set(baseline(old)['files'])-before['files'].keys() if old else set()
        scope_reset=bool(old and (prior_meta.get(MODEL)!=before['metadata'].get(MODEL)
            or any(prior_meta.get(CONFIG_PATH)!=before['metadata'].get(CONFIG_PATH)
                   or private(path) or (root/path).exists() for path in hidden)))
        if scope_reset:old={}
        graph=build_graph(root,cfg,history_limit=0,fact_cache=cache)
        if cache is not None:cache.release_build_inputs()
        require(graph['source']['git_head']==head,'Изменилась ревизия Git')
        enrich(graph,MetricsOptions(**cfg.metrics))
        graph['stats']=graph_stats(graph)
        errors=[p.message for p in validate_graph(graph) if p.severity=='error']
        require(not errors,'Ошибка структуры рабочей карты '+str(errors[:3]))
        require(baseline(graph)==before,'Во время сборки изменились файлы. Повторите попытку.')
        diff=compare(old,graph)
        info=dict(available=diff['available'],changed=diff.get('changed'),runtime_verified=False,
                  unparsed=diff.get('unparsed',[])[:10],
                  examples=[{k:r[k] for k in ('kind','endpoint','host') if k in r} for r in diff['changes'][:10]])
        del diff  # info retains only the original bounded summary
        from .processes import review as process_review
        full_changes=delta(baseline(old),before)
        changes=compact(full_changes)
        from .change_context import build,edits
        from .workflow import policy
        paths=edits(full_changes)
        # Keep private memory and evidence out of the working map and its receipt.
        context=build(root,policy(root),full_changes,basis='index')
        change_summary=dict(basis='scope_reset' if scope_reset else 'index',edited=len(paths),by_kind=context['by_kind'],
                            linked_checks=context['checks']['total'],next_tool='change_context')
        processes=process_review(old,graph,paths)
        del old, prior_meta, full_changes, context, paths
        graph['source']['working_preview']=True
        def guard():
            require(not local(root,PRIMARY_PENDING).is_file() and before==inputs(root,cfg) and key==digest_or_none(base) and revision(root)==head,
                    'Проект изменился во время наблюдения. Повторите попытку.')
        # Only the inactive slot is written. Recheck all inputs just before switching.
        outputs={}
        dest=local(root,folder+'graph.json')
        atomic_text(dest,json.dumps(graph,ensure_ascii=False,separators=(',',':')))
        outputs['graph.json']=digest_or_none(dest)
        dest=local(root,folder+'map.html')
        atomic_text(dest,render_html(build_view(graph,title='Рабочая карта · предварительная сборка',ide='',root='')))
        outputs['map.html']=digest_or_none(dest)
        architecture=overview(graph['architecture'],'working')
        del graph  # the inactive artifact is already serialized; keep only the bounded overview
        facts=cache.save(slot) if cache else None
        stats=dict(parsed=cache.parsed,reused=cache.reused,stored=bool(facts),dependencies=cache.dependencies,
                   git_candidates=len(priority.intersection(before['files']))) if cache else None
        cache=None
        guard()
        data=dict(schema=1,head=head,slot=slot,facts=facts,version=__version__,inputs=worklog.digest(before),base=key,
                  change_summary=change_summary,changes=changes,processes=processes,behavior=info,outputs=outputs,architecture=architecture)
        atomic_text(local(root,HOME+'state.json'),json.dumps(dict(data,checksum=worklog.digest(data)),ensure_ascii=False))
        return dict(current(root,before,key),rebuilt=True,cache=stats)

def watch(root,interval=10,cycles=None):
    from yaml import YAMLError
    require(1<=interval<=86400 and (cycles is None or cycles>0),'Проверьте интервал и число проходов')
    while True:
        try:
            result=once(root)
        except (YAMLError,AttributeError) as exc:
            # An editor may briefly expose an incomplete document. Never print YAML fragments.
            result=dict(status='retry',error=type(exc).__name__,action='Проверьте формат настроек и входных файлов.')
        except (ValueError,OSError,RuntimeError,KeyError,TypeError,SyntaxError) as exc:
            result=dict(status='retry',error=str(exc))
        print(json.dumps(result,ensure_ascii=False),flush=True)
        if cycles is not None:
            cycles-=1
            if not cycles:return 0 if result['status']=='current' else 1
        time.sleep(interval)
