"""Scope-bound annotation excerpts, not an authority grant or prose classifier.

An active release may explicitly pin a structured annotation declaration. Each
claim binds one proven generated-row anchor to one exact, independently pinned
source line. The line itself is the visible description; arbitrary text in a
claim is not accepted. Historical proof/text stays private and append-only.
"""
from copy import deepcopy
import hashlib
import json
from . import row_annotations as ann
from .freshness import local
from .release import require, read_json, strict_object, valid_sha
from .scope import authority, stamp
from .knowledge import allowed

STORE = '.projectmap/private-sessions/scope-annotation-proofs.json'
ERROR = 'Scoped annotation proof invalid or stale; verify the active declaration and source'
MAX_FILE = 2_000_000
MAX_RECORDS = 10000


def digest(raw):return hashlib.sha256(raw).hexdigest()


def exact_bytes(root,path,scope):
    from .scope import _public_stamp
    public=_public_stamp(root)
    require(public[1]==scope and isinstance(path,str) and allowed(path) and path in scope.pins,ERROR)
    target=local(root,path)
    require(target.is_file() and target.stat().st_size<=MAX_FILE,ERROR)
    require(_public_stamp(root)==public,ERROR)
    raw=target.read_bytes()
    require(_public_stamp(root)==public and len(raw)<=MAX_FILE and digest(raw)==scope.pins[path],ERROR)
    return raw


def parse(raw):
    def reject(_):raise ValueError(ERROR)
    return json.loads(raw.decode('utf-8-sig'),object_pairs_hook=strict_object,parse_constant=reject)


def encode(history):
    body=dict(schema=1,records=sorted(history,key=ann.digest))
    require(len(body['records'])<=MAX_RECORDS,ERROR)
    content=json.dumps(dict(body,checksum=ann.digest(body)),ensure_ascii=False,sort_keys=True,indent=2)+'\n'
    require(len(content.encode('utf8'))<=ann.MAX_BYTES,ERROR)
    return content


def load(path):
    if not path.is_file():return []
    require(path.stat().st_size<=ann.MAX_BYTES,ERROR)
    value=read_json(path)
    require(isinstance(value,dict) and set(value)=={'schema','records','checksum'} and value['schema']==1,ERROR)
    records=value['records']
    require(isinstance(records,list) and len(records)<=MAX_RECORDS and value['checksum']==ann.digest({'schema':1,'records':records}),ERROR)
    digests=set()
    for r in records:
        require(isinstance(r,dict) and set(r)=={'id','section','key','text','anchor','proof'} and
                isinstance(r['id'],str) and ann.ID_RE.fullmatch(r['id']) and r['section'] in ann.SECTIONS and
                all(isinstance(r[k],str) and r[k] for k in ('key','text')),ERROR)
        ann.check_anchor(r['anchor'])
        proof=r['proof']
        require(isinstance(proof,dict) and set(proof)=={'schema','authority','config_sha256','declaration','declaration_sha256','source','source_sha256','line','text_sha256','anchor_sha256'} and
                proof['schema']==1 and (proof['config_sha256'] is None or valid_sha(proof['config_sha256'])) and all(valid_sha(proof[k]) for k in ('authority','declaration_sha256','source_sha256','text_sha256','anchor_sha256')) and
                all(allowed(proof[k]) for k in ('declaration','source')) and type(proof['line']) is int and proof['line']>0 and
                digest(r['text'].encode('utf8'))==proof['text_sha256'] and ann.digest(r['anchor'])==proof['anchor_sha256'],ERROR)
        key=ann.digest(r);require(key not in digests,ERROR);digests.add(key)
    return records


def history_sealed(root,path):
    """Use a prior generation receipt, including quarantined historical bytes.

    This is continuity evidence, not cryptographic authority against an owner
    process. A corrupt/unreceipted historical ledger must not silently acquire
    new trust or be dropped. No inactive source is read.
    """
    from .freshness import RECEIPT,sha
    if not path.is_file():return True
    expected=sha(path)
    files=[local(root,RECEIPT)]
    folder=local(root,'.projectmap/private-sessions/scope-history')
    prefix=hashlib.sha256(RECEIPT.encode()).hexdigest()[:16]+'-'
    if folder.is_dir():
        files.extend(p for p in folder.glob(prefix+'*.bin') if p.is_file() and p.resolve()==p and
                     p.stat().st_size<=MAX_FILE and valid_sha(p.stem[len(prefix):]) and sha(p)==p.stem[len(prefix):])
    for p in files:
        try:
            if p.stat().st_size>MAX_FILE:continue
            v=read_json(p)
            if v.get('artifacts',{}).get(STORE)==expected:return True
        except (OSError,ValueError,TypeError,AttributeError):continue
    return False


def project(root,graph,cfg,records,history):
    """Return exact active excerpt rows and append-only historical proofs.

    Never read a path before checking its membership in the active authority.
    Recompute every proof, including row identity and exact source bytes. Old
    private history never establishes present authority by itself.
    """
    from .release import read_model
    from .scaffold import is_unfinished
    try:
        scope=authority(root,cfg)
        if scope is None:return [],history
        require(graph.get('source',{}).get('authority')==stamp(scope),ERROR)
        model=read_model(root,graph)
        profile=model['profiles'][scope.name]
        current,counts=ann.anchors(graph,cfg)
        projected=[];seen=set();history=deepcopy(history)
        known={ann.digest(r) for r in history}
        ids={r['id'] for r in records}|{r['id'] for r in history}
        for path in profile.get('annotation_sources',[]):
            doc=parse(exact_bytes(root,path,scope))
            require(isinstance(doc,dict) and set(doc)=={'schema','records'} and doc['schema']==1 and
                    isinstance(doc['records'],list) and len(doc['records'])<=MAX_RECORDS,ERROR)
            for claim in doc['records']:
                require(isinstance(claim,dict) and set(claim)=={'section','key','source','line','text_sha256'} and
                        claim['section'] in ann.SECTIONS and isinstance(claim['key'],str) and claim['key'] and
                        isinstance(claim['source'],str) and claim['source']!=path and type(claim['line']) is int and
                        claim['line']>0 and valid_sha(claim['text_sha256']),ERROR)
                pair=(claim['section'],claim['key']);anchor=current.get(pair)
                require(pair not in seen and counts.get(pair)==1 and anchor and anchor['proven'] and anchor['paths'] and
                        set(anchor['paths'])<=set(scope.pins) and all(scope.pins[p]==h for p,h in anchor['hashes'].items()),ERROR)
                seen.add(pair)
                if len(seen)>MAX_RECORDS:raise ValueError(ERROR)
                source=claim['source'];raw=exact_bytes(root,source,scope)
                lines=raw.decode('utf-8-sig').splitlines()
                require(claim['line']<=len(lines),ERROR)
                text=lines[claim['line']-1].strip()
                # Exact line excerpt with explicitly defined surrounding-space
                # normalization. No synthesized, edited or free text claim.
                require(text and len(text)<=600 and not is_unfinished(text) and all(ord(c)>=32 for c in text) and
                        digest(text.encode('utf8'))==claim['text_sha256'].lower(),ERROR)
                old_ids={r['id'] for r in history if (r['section'],r['key'])==pair and r['text']==text and
                         ann.same_identity(r['anchor'],anchor)}
                legacy_ids={r['id'] for r in records if (r['section'],r['key'])==pair and r['text']==text and
                            r['status']!='retired' and ann.exact_identity(r['anchor'],anchor)}
                candidates=old_ids or legacy_ids
                require(len(candidates)<=1,ERROR)
                ident=next(iter(candidates)) if candidates else ann.make_id(*pair,anchor,text,0,ids)
                ids.add(ident)
                proof=dict(schema=1,authority=scope.digest,config_sha256=graph['source']['metadata'].get('.projectmap/config.yaml'),
                           declaration=path,declaration_sha256=scope.pins[path],
                           source=source,source_sha256=scope.pins[source],line=claim['line'],
                           text_sha256=digest(text.encode('utf8')),anchor_sha256=ann.digest(anchor))
                item=dict(id=ident,section=pair[0],key=pair[1],text=text,anchor=deepcopy(anchor),proof=proof)
                tag=ann.digest(item)
                if tag not in known:history.append(item);known.add(tag)
                projected.append({k:deepcopy(v) for k,v in item.items() if k!='proof'}|dict(
                    status='bound',reason='active_pinned_source_excerpt',known_hashes=[deepcopy(anchor['hashes'])],
                    provenance='pinned_scope_excerpt',scope_source_proof=proof))
        require(authority(root,cfg)==scope,ERROR)
        return sorted(projected,key=lambda r:r['id']),sorted(history,key=ann.digest)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):
        raise ValueError(ERROR) from None


def workflow_claims(root,graph,cfg):
    """Publish only exact pinned source excerpts, with explicit scoped roles.

    This is structured declared project intent, not proof a rule was enforced.
    No legacy policy, memory or arbitrary prose is imported by this path.
    """
    from .release import read_model
    from .worklog import identifier
    try:
        scope=authority(root,cfg)
        require(scope is not None and graph['source']['authority']==stamp(scope),ERROR)
        model=read_model(root,graph);profile=model['profiles'][scope.name]
        results=[];seen=set()
        for declaration in profile.get('workflow_sources',[]):
            doc=parse(exact_bytes(root,declaration,scope))
            require(isinstance(doc,dict) and set(doc)=={'schema','records'} and doc['schema']==1 and
                    isinstance(doc['records'],list) and len(doc['records'])<=MAX_RECORDS,ERROR)
            for row in doc['records']:
                require(isinstance(row,dict) and set(row)=={'id','kind','source','line','text_sha256','paths','checks','required'} and
                        row['kind'] in {'goal','constraint','decision'} and type(row['line']) is int and row['line']>0 and
                        valid_sha(row['text_sha256']) and type(row['required']) is bool,ERROR)
                key=identifier(row['id']);require(key not in seen,ERROR);seen.add(key)
                require(len(seen)<=MAX_RECORDS,ERROR)
                paths=row['paths'];checks=row['checks']
                require(isinstance(paths,list) and paths and all(isinstance(p,str) and p in scope.pins for p in paths) and
                        len(paths)==len(set(paths)) and isinstance(checks,list) and all(isinstance(c,str) and c in profile.get('checks',{}) for c in checks) and
                        len(checks)==len(set(checks)) and (not row['required'] or bool(checks)),ERROR)
                source=row['source'];require(source in paths and source!=declaration,ERROR)
                lines=exact_bytes(root,source,scope).decode('utf-8-sig').splitlines()
                require(row['line']<=len(lines),ERROR)
                text=lines[row['line']-1].strip()
                require(bool(text) and len(text)<=600 and all(ord(c)>=32 for c in text) and digest(text.encode('utf8'))==row['text_sha256'].lower(),ERROR)
                results.append(dict(id=key,kind=row['kind'],text=text,paths=sorted(paths),checks=sorted(checks),required=row['required'],
                         declared=True,enforced=False,source_proof=dict(source=source,line=row['line'],source_sha256=scope.pins[source],
                           text_sha256=digest(text.encode('utf8')),declaration=declaration,declaration_sha256=scope.pins[declaration],
                           authority=scope.digest,config_sha256=graph['source']['metadata'].get('.projectmap/config.yaml'))))
        require(authority(root,cfg)==scope,ERROR)
        return sorted(results,key=lambda r:(r['kind'],r['id']))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):
        raise ValueError('Scoped workflow source proof invalid or stale') from None
