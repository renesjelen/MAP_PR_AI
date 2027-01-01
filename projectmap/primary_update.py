"""Primary incremental publication, independent of the working observer.

The receipt is still the authoritative completed generation. The private
journal blocks tool reads during an interrupted multi-file publication and
allows idempotent restoration without overwriting an outside edit.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from . import __version__, worklog
from .atlas import render_atlas
from .build import build_graph, graph_stats
from .config import load_config
from .context import load_graph
from .continuity import baseline, inputs
from .export import render
from .fact_cache import FactCache, PRIMARY_STORE, git_paths
from .following import exclusive
from .freshness import (HTML, ATLAS, RECEIPT, PRIMARY_PENDING, local, sha,
                        digest_or_none, verify, _ignored_root, _EMPTY)
from .knowledge_tools import revision
from .metrics import MetricsOptions, enrich
from .release import require
from .scaffold import render_document
from . import row_annotations as annotations
from .schema import validate_graph, protect_existing_graph
from .view import build_view

STATE=PRIMARY_STORE+'state.json'
LOCK=PRIMARY_STORE+'writer.lock'
JOURNAL=PRIMARY_PENDING.rsplit('/',1)[0]+'/'

def _hash(raw):
    return hashlib.sha256(raw).hexdigest()

def _bytes(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='wb',dir=path.parent,delete=False) as out:
        temporary=Path(out.name)
        try:
            out.write(raw);out.flush();os.fsync(out.fileno())
        except BaseException:
            out.close();temporary.unlink(missing_ok=True);raise
    from .atomic_replace import replace
    try:replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)

def _json(path,value):
    _bytes(path,json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf8'))

def _sealed(value):
    return dict(value,checksum=worklog.digest(value))

def _read(path):
    value=json.loads(path.read_text('utf8'))
    require(isinstance(value,dict) and value.pop('checksum')==worklog.digest(value),'Invalid publication checksum')
    return value

def pending(root):
    return local(root,PRIMARY_PENDING).is_file()

class Publication:
    def __init__(self,root,outputs):
        self.root=root
        self.marker=local(root,PRIMARY_PENDING)
        self.outputs={p.relative_to(root).as_posix():p for p in outputs}
        require(len(self.outputs)==len(outputs),'Publication paths overlap')
        if self.marker.exists():self.recover()
        from uuid import uuid4
        self.generation=uuid4().hex
        self.closed=False
        self.rows={}
        for i,(name,path) in enumerate(self.outputs.items()):
            old=digest_or_none(path)
            backup=self._backup(i,self.generation)
            if old:
                raw=path.read_bytes()
                require(_hash(raw)==old,'An output changed during backup')
                _bytes(backup,raw)
            self.rows[name]=dict(old=old,now=old,known=[old],backup=i)
        self._mark(initial=True)
    def _backup(self,index,generation=None):
        return local(self.root,JOURNAL+(f'backup-{generation}-{index}.bin' if generation else f'backup-{index}.bin'))
    def _owner(self,*,rows=True):
        require(not self.closed and self.marker.is_file(),'Publication generation is no longer active')
        marker=_read(self.marker)
        require(marker.get('schema')==2 and marker.get('generation')==self.generation
                and (not rows or marker.get('rows')==self.rows),'Publication generation changed')
        return marker
    def _mark(self,*,initial=False):
        if initial:require(not self.marker.exists(),'Another publication generation is active')
        else:self._owner(rows=False)
        _json(self.marker,_sealed(dict(schema=2,generation=self.generation,rows=self.rows)))
    def write(self,path,text):
        self._owner()
        name=path.relative_to(self.root).as_posix()
        require(path==local(self.root,name),'Publication destination changed')
        row=self.rows[name]
        require(digest_or_none(path)==row['now'],'An output changed outside update')
        data=text.encode('utf8');new=_hash(data)
        if new==row['now']:return
        row['now']=new
        if new not in row['known']:row['known'].append(new)
        self._mark()
        self._owner()
        _bytes(path,data)
        self._owner()
        require(digest_or_none(path)==new,'Publication write did not match its digest')
    def recover(self):
        data=_read(self.marker)
        rows=data.get('rows')
        import re
        generation=data.get('generation')
        require((data.get('schema')==1 and generation is None or
                 data.get('schema')==2 and isinstance(generation,str) and re.fullmatch('[a-f0-9]{32}',generation))
                and isinstance(rows,dict) and set(rows)==set(self.outputs),
                'Unexpected interrupted publication destination')
        if hasattr(self,'generation'):
            require(not self.closed and self.generation==generation,'Publication recovery generation changed')
        def same():
            require(self.marker.is_file() and _read(self.marker)==data,'Publication recovery generation changed')
        # Validate all recorded backups before restoring any destination.
        restore=[]
        for i,(name,path) in enumerate(self.outputs.items()):
            row=rows[name]
            require(row.get('backup')==i and isinstance(row.get('known'),list)
                    and row.get('old') in row['known'] and row.get('now') in row['known'],'Invalid publication record')
            old=row['old'];raw=None
            if old is not None:
                raw=self._backup(i,generation).read_bytes()
                require(_hash(raw)==old,'Invalid prior generation backup')
            restore.append((path,row,raw))
        # A scope transition overrides availability: never restore an old
        # public generation when its recorded receipt does not match current.
        from .scope import authority, stamp
        from .config import load_config_public
        invalid_scope=False
        try:
            scope=authority(self.root)
            if scope is not None:
                scope=authority(self.root,load_config_public(self.root))
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
            scope=None;invalid_scope=True
        prior_receipt=None
        for path,row,raw in restore:
            if path == local(self.root,RECEIPT) and raw is not None:
                try:prior_receipt=json.loads(raw)
                except (ValueError,TypeError):pass
        prior_authority=prior_receipt.get('authority') if isinstance(prior_receipt,dict) else None
        revoked=invalid_scope or prior_authority!=stamp(scope)
        conflicts=0
        for path,row,raw in restore:
            same()
            actual=digest_or_none(path)
            # Do not destroy independent edits. The old receipt will not
            # validate against an outside change and the next build rechecks it.
            if actual not in row['known']:
                conflicts+=1;continue
            from .scope_records import STORE as SCOPE_PROOFS
            if revoked and path not in {local(self.root,annotations.LEDGER),local(self.root,SCOPE_PROOFS)}:
                if raw is not None:
                    _bytes(local(self.root,QUARANTINE+'rollback-'+_hash(raw)+'.bin'),raw)
                if actual is not None:
                    quarantine_file(self.root,path)
                continue
            if actual==row['old']:continue
            if raw is None:path.unlink(missing_ok=True)
            else:_bytes(path,raw)
        if revoked:
            # Slots and writer temporaries are outside the publication target
            # list. Move them to private history before clearing the pending
            # marker; any failure leaves recovery retryable, never readable.
            quarantine_cache_scope(self.root)
        same()
        self.marker.unlink()
        self._discard_backups(generation)
        self.closed=True
        return conflicts
    def _discard_backups(self,generation=None):
        for i in range(len(self.outputs)):
            self._backup(i,generation).unlink(missing_ok=True)
    def finish(self):
        self._owner()
        require(all(digest_or_none(path)==self.rows[name]['now'] for name,path in self.outputs.items()),
                'Publication destination changed before finish')
        self.marker.unlink()
        self.closed=True
        self._discard_backups(self.generation)

def previous(root,graph_path):
    try:
        path=local(root,STATE)
        if not path.is_file() or path.stat().st_size>100_000:return {}
        value=_read(path)
        if (value.get('schema')!=1 or value.get('version')!=__version__
                or value.get('slot') not in ('a','b')
                or value.get('graph')!=digest_or_none(graph_path)):
            return {}
        from .scope import authority
        scope=authority(root)
        if scope is not None and value.get('scope_digest')!=scope.digest:return {}
        return value
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError):
        return {}

def _cache_stats(cache,reason):
    if cache is None:return dict(mode=reason,parsed=0,reused=0,stored=False)
    return dict(mode=reason,parsed=cache.parsed,reused=cache.reused,stored=False,
                dependencies=cache.dependencies)

def _refresh_descriptions(root,path,cfg):
    if os.getenv('PROJECTMAP_NO_MODELS')!='1' and cfg.description_model and cfg.description_paths:
        from .descriptions import refresh
        from .mcp_server import Graph
        g=Graph(root,path)
        if cfg.description_paths==['auto']:
            cfg.description_paths=sorted({n['path'] for n in g.nodes.values() if n['kind']=='symbol' and n.get('span')})
        refresh(g,cfg)

QUARANTINE = '.projectmap/private-sessions/scope-history/'


def preserve_prose(root, path):
    if not path.is_file():
        return
    digest=sha(path)
    target=local(root,QUARANTINE+'authored-'+digest+'.md')
    if not target.exists():
        _bytes(target,path.read_bytes())
    require(sha(target)==digest,'Historical prose proof mismatch')


def quarantine_file(root,path):
    if not path.is_file():return
    digest=sha(path)
    suffix=hashlib.sha256(path.relative_to(root).as_posix().encode()).hexdigest()[:16]
    destination=local(root,QUARANTINE+suffix+'-'+digest+'.bin')
    destination.parent.mkdir(parents=True,exist_ok=True)
    if destination.exists():
        require(sha(destination)==digest,'Historical artifact proof mismatch')
        require(sha(path)==digest,'Artifact changed during quarantine')
        path.unlink()
    else:
        require(sha(path)==digest,'Artifact changed during quarantine')
        os.replace(path,destination)
    require(sha(destination)==digest,'Historical artifact proof mismatch')
    proof=destination.with_suffix('.json')
    _json(proof,_sealed(dict(schema=1,original=path.relative_to(root).as_posix(),sha256=digest,
                             artifact=destination.name,status='historical_not_active')) )


def quarantine_cache_scope(root):
    """Quarantine only known tool-owned slots, pointers and stream temporaries."""
    import re
    from .fact_cache import STORE, CACHE_TEMP_PREFIX
    from .following import HOME
    paths=[local(root,STATE),local(root,HOME+'state.json')]
    for slot in ('a','b'):
        paths.extend(local(root,HOME+slot+'/'+name) for name in ('graph.json','map.html'))
    for store in (PRIMARY_STORE,STORE):
        directory=local(root,store)
        paths.extend(local(root,store+slot+'.json') for slot in ('a','b'))
        if directory.is_dir():
            for temp in directory.iterdir():
                # Dedicated stores: recognize B's legacy tmp random names and
                # the explicit new prefix. No arbitrary files or writer locks.
                if not re.fullmatch(r'(?:tmp|'+re.escape(CACHE_TEMP_PREFIX)+r')[a-z0-9_]{8}',temp.name):
                    continue
                info=temp.lstat()
                require(not temp.is_symlink() and not getattr(info,'st_file_attributes',0)&0x400
                        and temp.resolve()==temp and temp.is_file(),'Unsafe cache temporary in revoked generation')
                paths.append(temp)
    for path in dict.fromkeys(paths):
        quarantine_file(root,path)


def quarantine_scope(root,scope,graph,md,html,atlas,receipt,state):
    from .scope import stamp
    old=None
    try:old=json.loads(receipt.read_text('utf8'))
    except (OSError,ValueError,TypeError):pass
    if isinstance(old,dict) and old.get('authority')==stamp(scope):
        return
    quarantine_cache_scope(root)
    paths=[graph,md,html,atlas,state,receipt]
    # All managed public derived artifacts (legacy exports, vectors, working
    # previews) lose authority together. Never touch source directories.
    out=local(root,'.projectmap/out')
    if out.is_dir():
        paths.extend(p for p in out.rglob('*') if p.is_file() and p.resolve()==p and not p.name.endswith('.lock'))
    for path in dict.fromkeys(paths):quarantine_file(root,path)


def update(root,*,full=False):
    root=root.resolve(strict=True)
    cfg=load_config(root)
    from .scope import authority, config as scoped_config, stamp
    scope=authority(root,cfg)
    cfg=scoped_config(root,cfg)
    graph_path=local(root,cfg.graph)
    md=local(root,(cfg.map_files or ['docs/PROJECT-MAP.md'])[0])
    html=local(root,HTML);atlas=local(root,ATLAS);receipt=local(root,RECEIPT);state=local(root,STATE)
    ledger=local(root,annotations.LEDGER)
    from .scope_records import STORE as SCOPE_PROOFS,load as load_scope_proofs,encode as encode_scope_proofs,project as project_scope_records,history_sealed
    scope_proofs=local(root,SCOPE_PROOFS)
    targets=[graph_path,md,html,atlas,receipt,state,ledger]+([scope_proofs] if scope is not None or scope_proofs.is_file() else [])
    require(len(set(targets))==len(targets),'Publication paths overlap')
    if _ignored_root(root,cfg):raise ValueError(_EMPTY)
    if not pending(root):protect_existing_graph(graph_path)
    with exclusive(root,lock_path=LOCK):
        # Recovery is done before any optional fast path and before reading prior facts.
        if pending(root):
            old=Publication.__new__(Publication)
            old.root=root;old.marker=local(root,PRIMARY_PENDING)
            old.outputs={p.relative_to(root).as_posix():p for p in targets}
            saved=_read(old.marker)
            saved_paths=set(saved.get('rows',{}))
            # Exact historical target ordering: scope proof ledger was appended
            # after I6/core targets, old RC2 omitted only annotation ledger.
            if SCOPE_PROOFS in saved_paths and SCOPE_PROOFS not in old.outputs:
                old.outputs[SCOPE_PROOFS]=scope_proofs
            for optional in (SCOPE_PROOFS,annotations.LEDGER):
                if optional not in saved_paths and optional in old.outputs:
                    del old.outputs[optional]
            old.recover()
        protect_existing_graph(graph_path)
        require(history_sealed(root,scope_proofs),'Historical scope annotation ledger is unverified; preserve it and repair local proof')
        if not full and not (os.getenv('PROJECTMAP_NO_MODELS')!='1' and cfg.description_model and cfg.description_paths):
            existing=verify(root)
            if existing.get('ok') and not existing.get('parsing',{}).get('grammar_errors') and existing.get('parsing',{}).get('cache_signature')!='unrecorded' and load_graph(graph_path)['source'].get('git_head')==revision(root):
                print(json.dumps(dict(existing,rebuilt=False,cache=dict(mode='unchanged',parsed=0,reused=0)),ensure_ascii=False))
                return 0
        # A previous broader or unproven generation is never the rollback
        # destination of a narrower public generation. Preserve its bytes in
        # a private local quarantine, without re-reading denied source files.
        prior_md=None;prior_md_hash=None;historic_graph=None;historic_ledger_trust=False
        if scope is not None and receipt.is_file() and graph_path.is_file():
            try:
                historic=json.loads(receipt.read_text('utf8'))['artifacts']
                historic_ledger_trust=not ledger.is_file() or historic.get(annotations.LEDGER)==digest_or_none(ledger)
                if historic_ledger_trust and historic.get(str(cfg.graph))==digest_or_none(graph_path):
                    candidate=load_graph(graph_path)
                    if not any(p.severity=='error' for p in validate_graph(candidate)):
                        historic_graph=candidate
            except (OSError,ValueError,TypeError,KeyError):pass
        virgin=not any(p.exists() for p in (graph_path,receipt,state,ledger,html,atlas))
        if scope is not None:
            if md.is_file():
                prior_md=md.read_text('utf8');prior_md_hash=sha(md)
            quarantine_scope(root,scope,graph_path,md,html,atlas,receipt,state)
        adoption=local(root,annotations.ADOPTION)
        prior=previous(root,graph_path);slot='b' if prior.get('slot')=='a' else 'a'
        tx=Publication(root,targets);committed=False
        try:
            records=annotations.load(ledger)
            scope_history=load_scope_proofs(scope_proofs) if scope is not None else []
            if adoption.is_file() and not virgin and not any(r.get("adoption_proof") for r in records):
                raise ValueError("Legacy adoption requires virgin primary outputs; previously consumed proof is missing")
            # Previous graph is historical proof only if its bytes are bound
            # to the last completed receipt. Current source may have changed.
            # A missing/corrupt or raw reindexed graph cannot prove a new row
            # is the former annotated entity merely because its key agrees.
            old_graph=historic_graph
            historic_graph=None  # old_graph now owns historical scope proof
            ledger_trusted=not ledger.is_file() or historic_ledger_trust
            try:
                old_receipt=json.loads(receipt.read_text("utf8"))
                artifacts=old_receipt["artifacts"]
                ledger_trusted=not ledger.is_file() or artifacts.get(annotations.LEDGER)==digest_or_none(ledger)
                if ledger_trusted and graph_path.is_file() and artifacts.get(str(cfg.graph))==digest_or_none(graph_path):
                    candidate=load_graph(graph_path)
                    if isinstance(candidate,dict) and not any(p.severity=="error" for p in validate_graph(candidate)):
                        old_graph=candidate
            except (OSError,ValueError,TypeError,KeyError):
                pass  # retain old_graph: previously receipt-bound private historical graph, not current proof
            candidate=None  # old_graph alone owns the validated historical graph
            history=500
            phase=[]
            cache=None
            digest=None
            for _ in range(4):
                t=time.perf_counter();priority=git_paths(root) if scope is None else None;before=inputs(root,cfg,priority);head=revision(root)
                snapshot_seconds=time.perf_counter()-t
                t=time.perf_counter();cache=None if full else FactCache(root,before,prior,store=PRIMARY_STORE)
                load_seconds=time.perf_counter()-t
                t=time.perf_counter()
                graph=build_graph(root,cfg,history_limit=history,fact_cache=cache)
                if cache is not None:cache.release_build_inputs()
                enrich(graph,MetricsOptions(**cfg.metrics));graph['stats']=graph_stats(graph)
                errors=[p.message for p in validate_graph(graph) if p.severity=='error']
                require(not errors,'Invalid primary graph: '+str(errors[:3]))
                require(baseline(graph)==before and graph['source'].get('git_head')==head,'Inputs changed while building primary graph')
                require(inputs(root,cfg)==before and revision(root)==head,'Inputs changed before primary publication')
                build_seconds=time.perf_counter()-t
                existing=md.read_text('utf8') if md.is_file() else prior_md
                try:
                    active_pins=annotations.active_profile_pins(root,graph)
                except ValueError:
                    # Release source drift / invalid journey is an ordinary
                    # rejected update, not an uncaught exception. The original
                    # graph and receipt remain intact. verify diagnoses details.
                    tx.recover()
                    print(json.dumps({"ok":False,"errors":["Release profile validation failed; run verify for details"]}))
                    return 1
                if virgin and adoption.is_file():
                    records=annotations.adopt_legacy(adoption,graph,cfg,root,existing,sha(md) if md.is_file() else prior_md_hash)
                virgin=False
                records=annotations.reconcile(records,old_graph,graph,cfg,existing,ledger_trusted=ledger_trusted)
                old_graph=None  # reconcile consumed the historical graph; next pass binds graph below
                ledger_trusted=True  # subsequent passes use only this transaction's in-memory records
                # An anchor alone proves identity, not arbitrary prose scope.
                # Automatic public rows require exact pinned source excerpts;
                # retain all other authored text privately.
                if scope is not None:
                    graph['row_annotations'],scope_history=project_scope_records(root,graph,cfg,records,scope_history)
                else:
                    graph['row_annotations']=annotations.visible(records,graph,cfg,root,active_pins)
                if scope is not None and existing is not None:
                    preserve_prose(root,md)
                mapped,summary=render_document(graph,cfg,None if scope is not None else existing,title=cfg.title or root.name)
                t=time.perf_counter()
                digest=cache.save(slot) if cache else None
                phase.append(dict(snapshot_seconds=snapshot_seconds,load_seconds=load_seconds,build_seconds=build_seconds,save_seconds=time.perf_counter()-t,
                                  cache=_cache_stats(cache,'full' if full else 'incremental')))
                phase[-1]['cache']['stored']=bool(digest)
                cache=None  # stats and persisted digest retained; next pass creates a new cache
                if mapped!=existing or not md.is_file():
                    tx.write(md,mapped)
                    after=inputs(root,cfg);rel=md.relative_to(root).as_posix()
                    allowed={k:v for k,v in after['files'].items() if k!=rel}=={k:v for k,v in before['files'].items() if k!=rel}
                    require(allowed and after['metadata']==before['metadata'] and revision(root)==head,'Project changed while updating Markdown')
                    # If the generated document is ignored, the graph already
                    # matches the full tracked snapshot and no extra pass is needed.
                    if after!=before:
                        prior=dict(slot=slot,facts=digest) if digest else {}
                        old_graph=graph  # next pass sees the actual projected annotation visibility
                        continue
                require(inputs(root,cfg)==before and revision(root)==head,'Project changed before committing primary graph')
                tx.write(ledger,annotations.serialize(records))
                if scope is not None:
                    tx.write(scope_proofs,encode_scope_proofs(scope_history))
                tx.write(graph_path,json.dumps(graph,ensure_ascii=False))
                _refresh_descriptions(root,graph_path,cfg)
                tx.write(html,render(build_view(graph,title=cfg.title or root.name,ide=cfg.ide,root=root.as_posix()),'html'))
                tx.write(atlas,render_atlas(graph))
                require(inputs(root,cfg)==before and revision(root)==head,'Inputs changed during primary publication')
                del graph  # verification must independently read persisted artifacts
                result=verify(root,seal=True,seal_writer=tx.write)
                if not result['ok']:
                    tx.recover()
                    print(json.dumps(result,ensure_ascii=False))
                    return 1
                tx.write(state,json.dumps(_sealed(dict(schema=1,version=__version__,slot=slot,facts=digest,
                          graph=sha(graph_path),inputs=worklog.digest(before),head=head,
                          **({'scope_digest':scope.digest} if scope is not None else {}))),ensure_ascii=False))
                require(inputs(root,cfg)==before and revision(root)==head,'Inputs changed before primary pointer commit')
                tx.finish();committed=True
                print(json.dumps(dict(result,rebuilt=True,cache=phase[-1]['cache'],phases=phase),ensure_ascii=False))
                return 0
            raise ValueError('Primary Markdown failed to converge in four passes')
        except BaseException:
            if not committed and tx.marker.exists():tx.recover()
            raise

