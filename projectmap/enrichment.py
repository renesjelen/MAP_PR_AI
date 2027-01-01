'''Owner-local enrichment inventory and explicit resume, independent of graph publication.'''
import json
import re
import sys
import time
from http.client import HTTPException
from collections import Counter
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from . import __version__, descriptions, neighbors, perspectives
from .config import load_config_public, CONFIG_PATH
from .freshness import local, PRIMARY_PENDING, RECEIPT, verify
from .scope import _public_stamp
from .schema import validate_graph
from .task_tools import CALLS


def _stamp(path):
    stat=path.stat()
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def snapshot(root):
    '''Never build or change a graph implicitly. Refuse scoped descriptions.'''
    before=_public_stamp(root)
    if before[1] is not None:
        raise ValueError('Enrichment is disabled for an active release scope')
    cfg=load_config_public(root)
    if local(root,PRIMARY_PENDING).is_file():
        raise ValueError('Primary update is incomplete; retry update first')
    path=local(root,cfg.graph)
    if not path.is_file():
        return cfg,None,None
    graph_stamp=_stamp(path)
    data=json.loads(path.read_text('utf8'))
    if not isinstance(data,dict) or any(p.severity=='error' for p in validate_graph(data)):
        raise ValueError('Invalid graph; update first')
    g=SimpleNamespace(root=root,path=path,data=data,nodes={n['id']:n for n in data['nodes']},inc={},out={})
    for e in data['edges']:
        g.inc.setdefault(e['to'],[]).append(e)
        g.out.setdefault(e['from'],[]).append(e)
    def guard():
        if (_public_stamp(root)!=before or local(root,PRIMARY_PENDING).is_file()
                or _stamp(path)!=graph_stamp):
            raise ValueError('Graph or configuration changed; retry after update')
    guard()
    return cfg,g,guard


def eligible(g,cfg):
    paths=set(cfg.description_paths)
    return [n for n in g.nodes.values() if n['kind']=='symbol' and n.get('span')
            and (cfg.description_paths==['auto'] or n['path'] in paths)
            and not cfg.is_ignored(n['path'])]


PATH_ORDER={'implementation':0,'tests':1,'generated':2,'vendor':3}


def path_group(node):
    """Path heuristic for work ordering only, never for graph inclusion."""
    path=node['path'].replace(chr(92),'/').casefold()
    parts=path.split('/')
    name=parts[-1]
    if set(parts[:-1]) & {'vendor','vendored','third_party','third-party','node_modules','external'}:
        return 'vendor'
    if (set(parts[:-1]) & {'generated','auto_generated'} or
            re.search(r'(?:[._-](?:gen|generated|pb)\.[a-z0-9]+)$',name)):
        return 'generated'
    if (set(parts[:-1]) & {'test','tests','fixtures','benchmark','benchmarks','e2e','eval','bench','__tests__'} or
            name.startswith('test_') or re.search(r'(?:_test|\.test|\.spec)\.[a-z0-9]+$',name)):
        return 'tests'
    return 'implementation'


def priority(node):
    return PATH_ORDER[path_group(node)]


def _layer(root, filename, keys, validator, model, enabled):
    result=dict(enabled=enabled,eligible=len(keys),stored=0,matching_ids=0,verified=None,state='missing',revision=None)
    if not enabled:
        result['state']='disabled'
    path=local(root,'.projectmap/out/'+filename)
    if not path.is_file():
        return result
    try:
        data=json.loads(path.read_text('utf8'))
        items=data['items']
        revision=data.get('revision')
        if not isinstance(items,dict) or not isinstance(revision,str) or not re.fullmatch('[0-9a-f]{64}',revision):
            raise ValueError('cache schema')
        result.update(stored=len(items),revision=revision)
        if not enabled:return result
        if data.get('model')!=model:
            result['state']='different_model'
            return result
        count=sum(1 for k,v in items.items() if k in keys and isinstance(v,dict) and
                  isinstance(v.get('hash'),str) and re.fullmatch('[0-9a-f]{64}',v['hash']) and validator(v.get('text')))
        result.update(matching_ids=count,state='complete_ids' if count==len(keys) else 'partial')
        return result
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        result['state']='invalid'
        return result


def status(root, *, exact=False):
    root=root.resolve()
    try:
        cfg,g,guard=snapshot(root)
        if g is None:
            return dict(project=root.name,graph='missing',state='not_indexed',nodes=0,edges=0)
        source=g.data.get('source',{})
        graph_state='legacy' if source.get('version')!=__version__ or not isinstance(source.get('metadata'),dict) else 'current_format'
        if graph_state=='current_format' and local(root,RECEIPT).is_file():graph_state='receipt_present'
        spans=[n for n in g.nodes.values() if n['kind']=='symbol' and n.get('span') and not cfg.is_ignored(n['path'])]
        nodes=eligible(g,cfg)
        keys={n['id'] for n in nodes}
        connected=set()
        for e in g.data['edges']:
            if e['rel'] in CALLS and e['from']!=e['to'] and e['from'] in keys and e['to'] in keys:
                connected.update((e['from'],e['to']))
        enabled=bool(cfg.description_model and cfg.description_paths)
        layers={
            'descriptions':_layer(root,'descriptions.json',keys,descriptions.valid,cfg.description_model,enabled),
            'perspectives':_layer(root,'perspectives.json',keys,perspectives.pair_ok,cfg.description_model,enabled and cfg.description_perspectives),
            'neighbors':_layer(root,'neighbors.json',connected,descriptions.valid,cfg.description_model,enabled and cfg.description_neighbors),
        }
        def check(name, data):
            layer=layers[name];layer['verified']=len(data)
            layer['state']='verified_fingerprints' if len(data)==layer['eligible'] else 'partial'
        if exact and enabled:
            # Verify only authorized paths. In a legacy graph the fingerprint
            # matches saved source + old graph, not the freshness of the whole graph.
            from .context import tracked_files
            visible=set(tracked_files(root,config=cfg))
            if any(n['path'] not in visible for n in nodes):
                raise ValueError('Description scope changed; update first')
            base={}
            if layers['descriptions']['state'] not in ('invalid','different_model'):
                if layers['descriptions']['state']!='missing':
                    base=descriptions.fresh(g,nodes,cfg.description_model)
                check('descriptions',base)
            if layers['perspectives']['enabled'] and layers['perspectives']['state'] not in ('invalid','different_model'):
                pairs={} if layers['perspectives']['state']=='missing' else descriptions.fresh(
                    g,nodes,cfg.description_model,filename=perspectives.CACHE,entries=perspectives.entries,validator=perspectives.pair_ok)
                check('perspectives',pairs)
            if layers['neighbors']['enabled']:
                if len(base)!=len(nodes):
                    layers['neighbors']['state']='blocked_by_descriptions'
                elif layers['neighbors']['state'] not in ('invalid','different_model'):
                    contextual={} if layers['neighbors']['state']=='missing' else descriptions.fresh(
                        g,nodes,cfg.description_model,filename=neighbors.CACHE,entries=partial(neighbors.entries,model=cfg.description_model))
                    check('neighbors',contextual)
        guard()
        active=[v for v in layers.values() if v['enabled']]
        state='structural_only' if not enabled else 'partial'
        if enabled and all(v['state']==('verified_fingerprints' if exact else 'complete_ids') for v in active):
            state='annotation_fingerprints_match' if exact else 'annotation_ids_complete'
        return dict(project=root.name,graph=graph_state,state=state,nodes=len(g.nodes),edges=len(g.data['edges']),
                    symbols_with_spans=len(spans),path_groups=dict(Counter(map(path_group,spans))),layers=layers,model=cfg.description_model or None,
                    exact=exact,model_revision_verified=False)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError) as exc:
        # Owner-local report contains status only; no source snippets or hidden paths.
        return dict(project=root.name,graph='unverified',state='blocked',error=type(exc).__name__)


def workspace(root, *, exact=False):
    root=root.resolve()
    return {'projects':[status(p,exact=exact) for p in sorted(root.iterdir(),key=lambda x:x.name.casefold())
                        if p.is_dir() and p.resolve()==p and ((p/'.git').exists() or (p/CONFIG_PATH).is_file())]}


def resume(root, *, max_items=None, core_first=True):
    from .following import exclusive
    from .primary_update import LOCK
    root=root.resolve()
    if max_items is not None and (type(max_items) is not int or max_items<1):
        raise ValueError('max-items must be a positive number')
    remaining=max_items
    # Preflight before creating even a lock file on a scoped or unindexed root.
    cfg,g,guard=snapshot(root)
    if g is None:raise ValueError('No graph; run update --no-models first')
    if not cfg.description_model or not cfg.description_paths:
        raise ValueError('Configure descriptions.model and descriptions.paths first')
    if g.data.get('source',{}).get('version')!=__version__:
        raise ValueError('Legacy graph: run update --no-models once, then resume; existing summary caches are retained')
    if not local(root,RECEIPT).is_file():
        raise ValueError('No verified receipt; run update --no-models first')
    with exclusive(root,lock_path=LOCK):
        cfg,g,guard=snapshot(root)
        if not verify(root).get('ok'):
            raise ValueError('Graph is not verified; run update --no-models first')
        guard()
        paths={n['path'] for n in eligible(g,cfg)}
        last={}
        def progress(name,done,total,attempted,pending):
            now=time.monotonic()
            if attempted==0 or attempted==pending or now-last.get(name,0)>=10:
                print(f'{name}: {done}/{total}; attempts {attempted}/{pending}',file=sys.stderr,flush=True)
                last[name]=now
        opts=dict(guard=guard,progress=progress,preserve_revision=True,priority=priority if core_first else None)
        stages=[('descriptions',descriptions.generate)]
        if cfg.description_perspectives:stages.append(('perspectives',perspectives.build))
        if cfg.description_neighbors:stages.append(('neighbors',neighbors.build))
        results={}
        for name, run in stages:
            guard()
            if remaining==0:
                return dict(ok=False,state='budget_exhausted',next_stage=name,stages=results)
            count,total,planned=run(g,cfg.description_model,paths,max_items=remaining,**opts)
            if remaining is not None:remaining-=planned
            results[name]=dict(verified=count,eligible=total,planned=planned)
            if count!=total:
                return dict(ok=False,state='budget_exhausted' if remaining==0 else 'partial',next_stage=name,stages=results)
        guard()
        if not verify(root).get('ok'):
            return dict(ok=False,state='graph_changed',stages=results)
        return dict(ok=True,state='complete',stages=results)


def command(args):
    if args.command=='enrichment-status':
        result=workspace(Path(args.workspace),exact=args.exact) if args.workspace else status(Path(args.root or '.'),exact=args.exact)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    try:
        result=resume(Path(args.root),max_items=args.max_items,core_first=args.order=="core-first")
    except (OSError,ValueError,KeyError,TypeError,IndexError,HTTPException) as exc:
        print(json.dumps(dict(ok=False,state='blocked',error=str(exc)),ensure_ascii=False),flush=True)
        return 2
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['ok'] else 1
