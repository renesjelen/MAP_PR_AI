"""Explicit, local runtime evidence ledger. No test execution or coverage dependency."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

LEDGER = '.projectmap/observations/runtime-coverage'
MAX_BYTES = 16 * 1024 * 1024
OUTCOMES = {'PASS', 'FAIL', 'SKIP', 'UNKNOWN', 'ERROR', 'XFAIL', 'XPASS'}
PHASES = {'setup', 'call', 'teardown'}


def need(ok, message='invalid runtime evidence'):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def packed(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value):
    need(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value), 'invalid evidence digest')
    return value


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out)
        out[key] = value
    return out


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: need(False))


def path_name(path):
    need(isinstance(path, str) and path not in ('', '.') and '\\' not in path and ':' not in path and not any(ord(c)<32 for c in path))
    p = PurePosixPath(path)
    need(not p.is_absolute() and p.as_posix() == path and '..' not in p.parts and '.' not in p.parts)
    need(all(not PureWindowsPath(s).is_reserved() and not s.endswith(('.', ' ')) for s in p.parts))
    return path


def node_path(node):
    need(isinstance(node, str) and '::' in node and node.split('::',1)[1] and len(node) <= 4096 and not any(ord(c)<32 for c in node))
    return path_name(node.split('::', 1)[0])


def safe_chain(path, *, missing=False):
    path = Path(path).absolute()
    need(path.resolve() == path, 'unsafe evidence path')
    for item in [*reversed(path.parents), path]:
        try:
            info = item.lstat()
        except FileNotFoundError:
            if missing:
                continue
            raise
        need(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400, 'unsafe evidence path')
    return path


def read(path):
    path = safe_chain(path)
    need(path.is_file() and path.stat().st_size <= MAX_BYTES, 'missing or oversized evidence')
    before = path.stat()
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        need(os.path.samestat(before, opened), 'evidence changed during read')
        raw = stream.read(MAX_BYTES + 1)
    safe_chain(path)
    after = path.stat()
    need(len(raw) <= MAX_BYTES and os.path.samestat(before, after) and before.st_mtime_ns == after.st_mtime_ns and before.st_size == after.st_size, 'evidence changed during read')
    return raw


def source_hash(root, path):
    try:
        return sha(read(root / path_name(path)))
    except (OSError, ValueError):
        return None


def visible(g):
    from .config import load_config_public
    from .context import tracked_files
    from .freshness import metadata, MODEL
    from .knowledge_tools import revision
    cfg = load_config_public(g.root)
    paths = set(tracked_files(g.root, config=cfg))
    meta = metadata(g.root)
    selected = None
    if meta.get(MODEL):
        # Fail closed for a changed/malformed release declaration; a current
        # map must attest the active profile before visible identifiers return.
        from .release import read_model
        model = read_model(g.root, g.data, check_disk=False)
        selected = model['active']
        paths &= set(model['profiles'][selected]['pins'])
    if hasattr(g, 'profile_paths'):
        paths &= set(g.profile_paths)
    workspace={p:source_hash(g.root,p) for p in sorted(paths) if not p.startswith('.projectmap/')}
    stamp = {'snapshot_complete':all(v is not None for v in workspace.values()), 'root': sha(os.path.normcase(str(g.root)).encode('utf-8')), 'profile': selected,
             'scope': sha(packed(sorted(paths))), 'workspace_snapshot': sha(packed(workspace)), 'metadata': sha(packed(meta)), 'revision_at_import': revision(g.root)}
    return paths, stamp


def snapshot(g, pins, paths):
    # Never open an excluded path. A partial manifest is not a current snapshot.
    return all(path in paths and source_hash(g.root, path) == pin for path, pin in pins.items())


def validate(data, manifest):
    need(isinstance(data, dict) and data.get('schema') == 1 and data.get('business_rule_verified') is False)
    need(isinstance(manifest, dict) and manifest.get('schema') == 1)
    run = data.get('run_id')
    need(isinstance(run, str) and re.fullmatch(r'[A-Za-z0-9._:-]{1,256}', run))
    need(run == manifest.get('run_id') and digest(data['capture_manifest_sha256']) == digest(manifest['capture_manifest_sha256']))
    d1, d2 = datetime.fromisoformat(data['captured_at']), datetime.fromisoformat(manifest['captured_at'])
    need(d1.tzinfo is not None and d2.tzinfo is not None and d1 == d2)
    pins = manifest['source_files']
    need(isinstance(pins, dict) and pins and len({path_name(p).casefold() for p in pins}) == len(pins))
    for pin in pins.values(): digest(pin)
    need(digest(data['source_digest']) == sha(packed(pins)))
    states = data['source_files']
    need(isinstance(states, dict) and set(states) == set(pins))
    for state in states.values():
        need(isinstance(state, dict) and state.get('status') in {'VERIFIED', 'UNKNOWN'})
        if state['status']=='VERIFIED': need(type(state.get('line_count')) is int and state['line_count'] >= 0)
    reports = data['test_reports']
    need(isinstance(reports, dict))
    collector=data.get('collector')
    timed=isinstance(collector,dict) and collector.get('name')=='projectmap-pytest-phase-trace'
    if timed:
        need(set(collector)=={'name','pytest','python','scope'} and collector['scope']=='single_process_current_thread'
             and all(isinstance(collector[k],str) and re.fullmatch(r'[A-Za-z0-9.+_-]{1,60}',collector[k]) for k in ('pytest','python')))
        rev=data.get('capture_revision')
        need(rev=='UNKNOWN' or isinstance(rev,str) and re.fullmatch('[a-f0-9]{40,64}',rev))
        need(manifest.get('collector')==collector and manifest.get('capture_revision')==rev)
        capture={k:manifest[k] for k in ('schema','run_id','captured_at','capture_revision','source_files','collector')}
        need(sha(packed(capture))==data['capture_manifest_sha256'],'capture metadata mismatch')
    for node, report in reports.items():
        need(node_path(node) in pins and isinstance(report, dict) and report.get('outcome') in OUTCOMES)
        phases = report.get('phase_outcomes')
        need(isinstance(phases, dict) and set(phases)<=PHASES and all(v in OUTCOMES for v in phases.values()))
        if timed:
            times=report.get('phase_durations_ms')
            need(isinstance(times,dict) and set(times)==set(phases)
                 and all(type(v) is int and 0<=v<=86400000 for v in times.values()))
            from .coverage_capture import outcome
            need(report['outcome']==outcome(phases),'phase outcome mismatch')
    obs = data['observations']
    need(isinstance(obs, list))
    seen = set()
    for row in obs:
        p = path_name(row['source_path']); n = row.get('nodeid'); ph = row.get('phase'); line = row['line']
        need(p in pins and digest(row['source_sha256']) == pins[p] and type(line) is int and line > 0)
        need(row['kind']=='line_executed' and row.get('run_id')==run and row.get('manifest_sha256')==data['manifest_sha256'] and row.get('capture_manifest_sha256')==data['capture_manifest_sha256'] and row.get('captured_at')==data['captured_at'] and row.get('assertion_or_business_rule_verified') is False)
        need(digest(row['coverage_sha256'])==digest(manifest['artifacts']['coverage']['sha256']))
        need(row.get('source_status')==states[p]['status'] and row.get('attribution') in {'EXACT','UNKNOWN'})
        if states[p]['status']=='VERIFIED': need(line<=states[p]['line_count'])
        if n is not None:
            need(node_path(n) in pins and n in reports and ph in PHASES and row['attribution']=='EXACT')
        else:
            need(ph is None and row['attribution']=='UNKNOWN')
        if timed:
            need(n is not None and row.get('phase_duration_ms')==reports[n]['phase_durations_ms'].get(ph)
                 and type(row.get('phase_duration_ms')) is int
                 and row['phase_outcome']==reports[n]['phase_outcomes'].get(ph)
                 and row['test_outcome']==reports[n]['outcome'],'phase evidence mismatch')
        if row.get('candidate_nodeid') is not None: node_path(row['candidate_nodeid'])
        need(row.get('phase_outcome') in OUTCOMES and row.get('test_outcome') in OUTCOMES)
        key=(p,line,n,ph,row.get('raw_context'))
        need(key not in seen); seen.add(key)
    return pins


def ledger_path(root):
    return safe_chain(root / LEDGER, missing=True)


def load_record(file):
    rec=decode(read(file)); seal=rec.pop('record_sha256'); need(digest(seal)==sha(packed(rec)), 'ledger record integrity failure'); data=rec['data']; pins=rec['pins']
    artifact_raw=base64.b64decode(rec['artifact_b64'],validate=True)
    manifest_raw=base64.b64decode(rec['manifest_b64'],validate=True)
    need(sha(artifact_raw)==rec['artifact_sha256'] and decode(artifact_raw)==data and sha(manifest_raw)==rec['manifest_sha256']==data['manifest_sha256'] and validate(data,decode(manifest_raw))==pins)
    need(rec['schema']==1 and sha(packed(pins))==data['source_digest'] and file.name==sha(data['run_id'].encode('utf-8'))+'.json')
    return rec

def import_run(g, artifact, artifact_sha, manifest_file):
    raw=read(artifact)
    need(sha(raw)==digest(artifact_sha), 'normalized artifact digest mismatch')
    data=decode(raw)
    manraw=read(manifest_file)
    need(sha(manraw)==digest(data['manifest_sha256']), 'manifest digest mismatch')
    manifest=decode(manraw)
    pins=validate(data,manifest)
    paths, stamp=visible(g)
    target=ledger_path(g.root) / (sha(data['run_id'].encode('utf-8'))+'.json')
    target=safe_chain(target, missing=True)
    if target.exists():
        old=load_record(target)
        need(old.get('artifact_sha256')==artifact_sha and old.get('manifest_sha256')==data['manifest_sha256'] and old.get('data')==data and old.get('pins')==pins, 'conflicting immutable run')
        return {'status':'ALREADY_IMPORTED'}
    need(stamp['snapshot_complete'] and set(pins)<=paths and snapshot(g,pins,paths), 'source snapshot unavailable or outside scope')
    need(all(v['status']=='VERIFIED' for v in data['source_files'].values()), 'incomplete normalized source evidence')
    if data.get('collector',{}).get('name')=='projectmap-pytest-phase-trace':
        for p,state in data['source_files'].items():
            content=read(g.root/p)
            need(sha(content)==pins[p] and len(content.splitlines())==state['line_count'],
                 'captured source coordinate bounds mismatch')
    record={'schema':1,'artifact_sha256':artifact_sha,'manifest_sha256':data['manifest_sha256'],'pins':pins,'binding':stamp,
            'imported_at':datetime.now(timezone.utc).isoformat(),'data':data,'artifact_b64':base64.b64encode(raw).decode('ascii'),'manifest_b64':base64.b64encode(manraw).decode('ascii')}
    target.parent.mkdir(parents=True,exist_ok=True)
    safe_chain(target.parent)
    record['record_sha256']=sha(packed(record))
    record_bytes=packed(record)
    need(len(record_bytes)<=MAX_BYTES,'ledger record exceeds size limit')
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
        temp=Path(tmp.name); tmp.write(record_bytes); tmp.flush(); os.fsync(tmp.fileno())
    try:
        now_paths, now_stamp=visible(g)
        need(now_stamp==stamp and snapshot(g,pins,now_paths),'source or scope changed during import')
        try: os.link(temp,target)
        except FileExistsError:
            old=load_record(target); need(old.get('artifact_sha256')==artifact_sha and old.get('data')==data and old.get('pins')==pins,'conflicting immutable run')
            return {'status':'ALREADY_IMPORTED'}
    finally:
        temp.unlink(missing_ok=True)
    return {'status':'IMPORTED'}


def report_outcome(report):
    phases=report.get('phase_outcomes',{})
    outcome=report.get('outcome','UNKNOWN')
    if outcome=='PASS' and not (set(phases)==PHASES and all(v=='PASS' for v in phases.values())): return 'UNKNOWN'
    return outcome


def project(g, targets=None):
    """Live, permission-filtered projection; not persisted in the canonical map."""
    result={'status':'UNKNOWN','business_rule_verified':False,'runtime_observations':[], 'test_results':[], 'suggested_static_tests':[]}
    try:
        paths, stamp=visible(g)
        requested=paths if targets is None else paths.intersection(targets)
        for edge in g.data.get('edges',[]):
            if edge['rel']!='covers': continue
            src=g.nodes.get(g.owner.get(edge['from']),{}).get('path'); dst=g.nodes.get(g.owner.get(edge['to']),{}).get('path')
            if src in paths and dst in requested: result['suggested_static_tests'].append({'test_path':src,'source_path':dst,'kind':'STATIC_INFERRED'})
        files=ledger_path(g.root)
        if not files.is_dir(): return result
        for file in sorted(files.glob('*.json')):
            rec=load_record(file); data=rec['data']; pins=rec['pins']
            # A record may only be read from its original root. A changed scope
            # is historical, and identifiers outside current paths never escape.
            if rec['binding']['root'] != stamp['root']: continue
            current=stamp['snapshot_complete'] and rec['binding']==stamp and snapshot(g,pins,paths)
            relation='CURRENT' if current else 'HISTORIC'
            common={'run_id':data['run_id'],'captured_at':data['captured_at'],'source_relation':relation,'artifact_sha256':rec['artifact_sha256'],'imported_at':rec['imported_at'],'import_revision':rec['binding']['revision_at_import'],'capture_revision':data.get('capture_revision','UNKNOWN') if data.get('collector',{}).get('name')=='projectmap-pytest-phase-trace' else 'UNKNOWN',
                    'source_digest':data['source_digest'],'capture_attested':False}
            hidden=set(pins)-paths
            def node_visible(node):
                return node_path(node) in paths and not any(p.casefold() in node.casefold() for p in hidden)
            related=set()
            for row in data['observations']:
                p=row['source_path']; node=row.get('nodeid'); candidate=row.get('candidate_nodeid')
                if p not in requested or (node is not None and not node_visible(node)) or (candidate is not None and not node_visible(candidate)): continue
                if node is not None: related.add(node)
                report=data['test_reports'].get(node,{})
                outcome=report_outcome(report)
                phase=row.get('phase'); phase_outcome=report.get('phase_outcomes',{}).get(phase,'UNKNOWN')
                trusted=(current and row['source_status']=='VERIFIED' and row['attribution']=='EXACT' and row.get('phase_outcome')==phase_outcome and row.get('test_outcome')==outcome)
                result['runtime_observations'].append({**common,'source_path':p,'source_sha256':row['source_sha256'],'line':row['line'],'nodeid':node,'phase':phase,'phase_duration_ms':row.get('phase_duration_ms') if data.get('collector',{}).get('name')=='projectmap-pytest-phase-trace' else None,'line_executed':True,'recorded_test_outcome':outcome,'recorded_phase_outcome':phase_outcome,'current_test_outcome':outcome if trusted else 'UNKNOWN'})
            # All test outcomes for map projection; impact only attributed tests.
            for node, report in sorted(data['test_reports'].items()):
                if not node_visible(node) or (targets is not None and node not in related): continue
                outcome=report_outcome(report)
                result['test_results'].append({**common,'nodeid':node,'recorded_outcome':outcome,'current_outcome':outcome if current else 'UNKNOWN','phase_outcomes':report['phase_outcomes'],'phase_durations_ms':report.get('phase_durations_ms') if data.get('collector',{}).get('name')=='projectmap-pytest-phase-trace' else None})
        after_paths, after_stamp=visible(g)
        if paths!=after_paths or stamp!=after_stamp: raise ValueError('scope or source changed')
        if result['runtime_observations'] or result['test_results']: result['status']='OBSERVED'
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {'status':'UNKNOWN','business_rule_verified':False,'runtime_observations':[], 'test_results':[], 'suggested_static_tests':[]}


def render_projection(g, targets=None):
    return json.dumps(project(g,targets),ensure_ascii=False,sort_keys=True)


def changed_capture_lines(root,path,revision,pin):
    """Bounded prior-line comparison only if the historical blob matches the pin.

    Git reads an exact visible path/blob, never runs filters or project code.
    Insert-only edits have no old line span and remain file-level candidates.
    """
    import difflib
    import subprocess
    try:
        if not isinstance(revision,str) or not re.fullmatch('[a-f0-9]{40,64}',revision):
            return None
        path_name(path);digest(pin)
        f=root/path
        if not f.is_file() or f.stat().st_size>2_000_000:return None
        current=read(f)
        if sha(current)==pin:return set()
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_OPTIONAL_LOCKS='0',GIT_TERMINAL_PROMPT='0',GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL=os.devnull,GIT_CEILING_DIRECTORIES=str(root.parent))
        cmd=['git','-C',str(root),'--no-replace-objects','--literal-pathspecs']
        top=subprocess.check_output([*cmd,'rev-parse','--show-toplevel'],env=env,stdin=subprocess.DEVNULL,timeout=10).decode('utf8').strip()
        if Path(top).resolve()!=root:return None
        spec=revision+':'+path
        size=int(subprocess.check_output([*cmd,'cat-file','-s',spec],env=env,stdin=subprocess.DEVNULL,timeout=10))
        if not 0<=size<=2_000_000:return None
        old=subprocess.check_output([*cmd,'cat-file','blob',spec],env=env,stdin=subprocess.DEVNULL,timeout=10)
        if len(old)!=size or sha(old)!=pin:return None
        a=old.decode('utf-8-sig').splitlines();b=current.decode('utf-8-sig').splitlines()
        if max(len(a),len(b))>10000:return None
        matcher=difflib.SequenceMatcher(None,a,b,autojunk=True)
        changed={i+1 for tag,i1,i2,_,_ in matcher.get_opcodes() if tag in ('replace','delete')
                 for i in range(i1,i2)}
        return changed if source_hash(root,path)==sha(current) else None
    except (OSError,ValueError,TypeError,UnicodeError,subprocess.SubprocessError):
        return None


def rerun_suggestions(g, targets, *, limit=200):
    """Prior attributed execution is useful for ranking reruns, never skipping.

    Source lines refer to the captured snapshot. Whole-workspace freshness
    remains the existing ledger boundary, so historic PASS is not current.
    """
    base=dict(status='UNKNOWN',advisory=True,can_skip_tests=False,tests_executed=False,
              business_rule_verified=False,total=0,truncated=False,items=[])
    if not targets:return base
    try:
        from .scope import _public_stamp
        public=_public_stamp(g.root)
        if not ledger_path(g.root).is_dir():return base
        result=project(g,set(targets))
        need(_public_stamp(g.root)==public,'scope changed during rerun projection')
        by_node={}
        for row in result['runtime_observations']:
            node=row.get('nodeid')
            if not node or row.get('phase') not in PHASES:
                continue
            key=(datetime.fromisoformat(row['captured_at']),row['run_id'],row['artifact_sha256'])
            group=by_node.get(node)
            if group is None or key>group['key']:
                group={'key':key,'row':row,'lines':{},'pins':{}}
                by_node[node]=group
            if key==group['key']:
                group['lines'].setdefault(row['source_path'],set()).add(row['line'])
                group['pins'][row['source_path']]=row['source_sha256']
        candidates=[]
        changed_cache={}
        for node,group in by_node.items():
            row=group['row']
            evidence=[]
            matched=False
            for p,lines in sorted(group['lines'].items()):
                key=(p,row['capture_revision'],group['pins'][p])
                if key not in changed_cache:
                    # Bound extra Git reads; remaining items stay file-level.
                    need(_public_stamp(g.root)==public,'scope changed during rerun projection')
                    changed_cache[key]=changed_capture_lines(g.root,*key) if (public[1] is None
                        and not hasattr(g,'profile_paths') and len(changed_cache)<64) else None
                    need(_public_stamp(g.root)==public,'scope changed during rerun projection')
                changed=changed_cache[key]
                overlap=sorted(lines.intersection(changed)) if changed is not None else []
                matched=matched or bool(overlap)
                evidence.append(dict(path=p,historical_lines=sorted(lines)[:12],line_count=len(lines),
                    changed_historical_lines=overlap[:12],line_match_basis='captured_blob_line_diff_candidate' if overlap else 'file_candidate'))
            candidates.append(dict(nodeid=node,reason='changed_captured_line' if matched else 'attributed_prior_execution',run_again=True,
                                   matched_changed_line=matched,
                                   recorded_outcome=row['recorded_test_outcome'],
                                   current_outcome=row['current_test_outcome'],
                                   source_relation=row['source_relation'],run_id=row['run_id'],
                                   captured_at=row['captured_at'],artifact_sha256=row['artifact_sha256'],
                                   origin_source_digest=row['source_digest'],evidence=evidence[:20],
                                   evidence_paths=len(evidence)))
        candidates.sort(key=lambda r:(not r['matched_changed_line'],r['recorded_outcome'] not in ('FAIL','ERROR'),r['nodeid']))
        need(_public_stamp(g.root)==public,'scope changed during rerun projection')
        base.update(status='SUGGESTED' if candidates else 'UNKNOWN',total=len(candidates),
                    truncated=len(candidates)>limit,items=candidates[:limit])
        return base
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return base
