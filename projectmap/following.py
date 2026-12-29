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

HOME='.projectmap/out/working/'

def current(root,now,index_digest):
    state=local(root,HOME+'state.json')
    if not state.is_file():return dict(status='absent')
    try:
        require(state.stat().st_size<=2000000,'Размер записи')
        data=json.loads(state.read_text('utf8'))
        checksum=data.pop('checksum')
        require(checksum==worklog.digest(data) and data['schema']==1,'Повреждён чек рабочей карты')
        if (data['version']!=__version__ or data['inputs']!=worklog.digest(now)
                or data['base']!=index_digest):
            return dict(status='stale')
        for filename in ('map.html','graph.json'):
            actual=digest_or_none(local(root,HOME+filename))
            require(actual and actual==data['outputs'][filename],'Рабочая карта не совпадает с чеком')
        return dict(status='current',html=HOME+'map.html',graph=HOME+'graph.json',
                    change_summary=data.get('change_summary'),changes=data['changes'],processes=data.get('processes'),behavior=data['behavior'],architecture=data.get('architecture'),verified_baseline=False)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return dict(status='invalid')

def preview(root):
    """Only serve the observer's graph if both its receipt and input files still match."""
    cfg=load_config(root)
    base=local(root,cfg.graph)
    key=digest_or_none(base)
    before=inputs(root,cfg)
    path=local(root,HOME+'graph.json')
    content=digest_or_none(path)
    require(content and current(root,before,key)['status']=='current',
            'Нет актуальной рабочей карты. Выполните follow --once, сохранив основание анализа.')
    graph=load_graph(path)
    require(baseline(graph)==before and graph['source'].get('working_preview') is True
            and content==digest_or_none(path) and key==digest_or_none(base) and before==inputs(root,cfg),
            'Рабочая карта изменилась во время чтения')
    return graph

@contextmanager
def exclusive(root):
    path=local(root,HOME+'observer.lock')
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

def once(root):
    from .build import build_graph,graph_stats
    from .metrics import MetricsOptions,enrich
    from .schema import validate_graph
    from .view import build_view
    from .export import render_html
    from .behavior import compare
    from .architecture import overview
    root=root.resolve(strict=True)
    cfg=load_config(root)
    for rel in (cfg.graph,*cfg.map_files):
        require(not local(root,rel).is_relative_to(root/HOME),'Рабочий каталог занят основной картой')
    with exclusive(root):
        base=local(root,cfg.graph)
        key=digest_or_none(base)
        before=inputs(root,cfg)
        saved=current(root,before,key)
        if saved['status']=='current':return dict(saved,rebuilt=False)
        old=load_graph(base) if key else {}
        graph=build_graph(root,cfg,history_limit=0)
        enrich(graph,MetricsOptions(**cfg.metrics))
        graph['stats']=graph_stats(graph)
        errors=[p.message for p in validate_graph(graph) if p.severity=='error']
        require(not errors,'Ошибка структуры рабочей карты '+str(errors[:3]))
        require(baseline(graph)==before,'Во время сборки изменились файлы. Повторите попытку.')
        diff=compare(old,graph)
        info=dict(available=diff['available'],changed=diff.get('changed'),runtime_verified=False,
                  unparsed=diff.get('unparsed',[])[:10],
                  examples=[{k:r[k] for k in ('kind','endpoint','host') if k in r} for r in diff['changes'][:10]])
        from .processes import review as process_review
        full_changes=delta(baseline(old),before)
        changes=compact(full_changes)
        from .change_context import build,edits
        from .workflow import policy
        paths=edits(full_changes)
        # Keep private memory and evidence out of the working map and its receipt.
        context=build(root,policy(root),full_changes,basis='index')
        change_summary=dict(basis='index',edited=len(paths),by_kind=context['by_kind'],
                            linked_checks=context['checks']['total'],next_tool='change_context')
        processes=process_review(old,graph,paths)
        graph['source']['working_preview']=True
        html=render_html(build_view(graph,title='Рабочая карта · предварительная сборка',ide='',root=''))
        files={'graph.json':json.dumps(graph,ensure_ascii=False,separators=(',',':')),'map.html':html}
        def guard():
            require(before==inputs(root,cfg) and key==digest_or_none(base),
                    'Проект изменился во время наблюдения. Повторите попытку.')
        guard()
        outputs={}
        for filename,text in files.items():
            dest=local(root,HOME+filename)
            atomic_text(dest,text)
            outputs[filename]=digest_or_none(dest)
        guard()
        data=dict(schema=1,version=__version__,inputs=worklog.digest(before),base=key,
                  change_summary=change_summary,changes=changes,processes=processes,behavior=info,outputs=outputs,architecture=overview(graph['architecture'],'working'))
        atomic_text(local(root,HOME+'state.json'),json.dumps(dict(data,checksum=worklog.digest(data)),ensure_ascii=False))
        return dict(current(root,before,key),rebuilt=True)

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
