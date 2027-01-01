"""Explicit local check execution, bound to the pre-edit task contract.

The project owner controls the host and journal. This is local provenance,
not tamper-proof attestation or independent acceptance. No MCP execution.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import signal
import threading
import time
from pathlib import Path
from uuid import uuid4

from . import worklog
from .config import load_config
from .context import tracked_files
from .freshness import atomic_text, local, sha
from .release import require, valid_sha
from .scope import _public_stamp
from .structured_report import wire

ERROR = 'Local execution requires an unscoped, current saved plan and review'
MAX_LOG = 2_000_000


def contracts(root, value, required):
    require(isinstance(value, dict) and len(value)<=64, 'Invalid check_commands')
    visible = set(tracked_files(root, config=load_config(root)))
    from .handoff_bundle import safe_text
    for key, spec in value.items():
        require(required.get(key)=='auto' and isinstance(spec,dict)
                and set(spec)=={'argv','expect','timeout','dependencies'}, 'Invalid auto check contract')
        argv = spec['argv']
        deps = spec['dependencies']
        require(isinstance(argv,list) and 1<=len(argv)<=64
                and all(isinstance(a,str) and len(a)<=2000 and '\x00' not in a
                        and '\r' not in a and '\n' not in a for a in argv)
                and bool(argv[0]) and safe_text(spec['expect'])
                and type(spec['timeout']) is int and 1<=spec['timeout']<=3600
                and isinstance(deps,list) and len(deps)<=256
                and all(isinstance(p,str) and p in visible for p in deps)
                and len(set(deps))==len(deps), 'Invalid argv, output marker, timeout or dependency paths')
    return value


def pins(root, spec):
    visible=set(tracked_files(root,config=load_config(root)))
    return {p:sha(local(root,p)) if p in visible else None for p in spec['dependencies']}


def executable(root, name):
    if name=='@python':
        return sys.executable
    found = shutil.which(name)
    if not found:
        raise ValueError('Executable missing; use an installed executable or @python')
    path=Path(found).resolve(strict=True)
    require(path.is_file() and (os.name!='nt' or path.suffix.lower() in ('.exe','.com')),
            'Only native executables are supported on Windows; use Python -m for scripts')
    return str(path)


def passed(raw, code, expect, timed_out):
    return not timed_out and code==0 and expect in raw.decode('utf-8',errors='replace')


def valid_execution(root, task, receipt, plan):
    """Validate persisted local runner data. A writable journal is not a trust boundary."""
    try:
        ex=receipt['execution']
        if not isinstance(ex,dict) or set(ex)!={'schema','contract_digest','output','output_sha256','dependencies','exit','timed_out'}:
            return False
        if ex['schema']!=1 or type(ex['exit']) is not int or type(ex['timed_out']) is not bool:
            return False
        spec=plan['data']['check_commands'][receipt['check']]
        if ex['contract_digest']!=worklog.digest(spec) or receipt['command']!=wire(spec['argv']):
            return False
        if not isinstance(ex['output'],str) or not re.fullmatch(r'run-[a-f0-9]{32}\.log',ex['output']) or not valid_sha(ex['output_sha256']):
            return False
        if not isinstance(ex['dependencies'],dict) or set(ex['dependencies'])!=set(spec['dependencies']) or not all(valid_sha(v) for v in ex['dependencies'].values()):
            return False
        path=local(root,worklog.folder(root,task).relative_to(root).as_posix()+'/'+ex['output'])
        if not path.is_file() or path.stat().st_size>MAX_LOG:
            return False
        raw=path.read_bytes()
        from hashlib import sha256
        if sha256(raw).hexdigest()!=ex['output_sha256'] or ex['exit']!=receipt['exit']:
            return False
        ok=passed(raw,ex['exit'],spec['expect'],ex['timed_out'])
        return receipt['expected']=='RUNNER_PASS' and receipt['observed']==('RUNNER_PASS' if ok else 'RUNNER_FAIL') and receipt['status']==('PASS' if ok else 'FAIL')
    except (KeyError,ValueError,TypeError,OSError,AttributeError):
        return False


def posix_group_available():
    # WNOWAIT preserves the owner's child PID until group signals are sent.
    # Avoid killpg on a reaped leader ID which could have been reused.
    return os.name=='posix' and all(hasattr(os,n) for n in
        ('waitid','P_PID','WEXITED','WNOHANG','WNOWAIT','killpg'))


def child_exited_unreaped(proc):
    event=os.waitid(os.P_PID,proc.pid,os.WEXITED|os.WNOHANG|os.WNOWAIT)
    return event is not None and event.si_pid==proc.pid


def stop_posix_group(proc):
    """Signal this new session's group before reaping its leader.

    A failed ownership probe must not signal a potentially reused PID.
    Detached/new-session descendants are outside this group and may survive.
    """
    child_exited_unreaped(proc)
    try:
        os.killpg(proc.pid,signal.SIGTERM)
    except ProcessLookupError:
        return
    time.sleep(.1)
    # Revalidate child ownership before the second signal, without waitpid.
    child_exited_unreaped(proc)
    try:
        os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError:
        pass


def capture(argv,root,timeout):
    """Drain combined output into a hard-capped buffer, not an unbounded file.

    Where WNOWAIT is available, start a separate POSIX session and stop its
    process group on timeout, error or normal leader exit before reaping.
    Windows and other platforms keep direct-only supervision; neither path
    can attest that detached descendants ended. Missing EOF cannot PASS.
    """
    raw=bytearray()
    overflow=threading.Event()
    finished=threading.Event()
    failed=threading.Event()
    mutex=threading.Lock()
    grouped=posix_group_available()
    proc=subprocess.Popen(argv,cwd=root,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT,shell=False,start_new_session=grouped)

    def drain():
        try:
            with proc.stdout as stream:
                while True:
                    chunk=os.read(stream.fileno(),65536)
                    if not chunk:
                        break
                    with mutex:
                        room=MAX_LOG-len(raw)
                        raw.extend(chunk[:room])
                    if len(chunk)>room:
                        overflow.set()
                        break
        except Exception:
            failed.set()
        finally:
            finished.set()

    worker=threading.Thread(target=drain,daemon=True)
    deadline=time.monotonic()+timeout
    timed_out=False
    try:
        worker.start()
        while not (child_exited_unreaped(proc) if grouped else proc.poll() is not None):
            if overflow.is_set() or failed.is_set():
                break
            remaining=deadline-time.monotonic()
            if remaining<=0:
                timed_out=True
                break
            overflow.wait(min(.05,remaining))
    finally:
        if grouped:
            # Never reap with poll/wait before the group cleanup. A failed
            # waitid/killpg is supervision failure, not a basis for a PASS.
            try:
                stop_posix_group(proc)
            except OSError:
                # If still an owned child, fall back to direct cleanup, but
                # retain the supervision failure. Never signal an unknown PID.
                try:
                    child_exited_unreaped(proc)
                    proc.kill()
                    proc.wait(timeout=2)
                except (OSError,subprocess.TimeoutExpired):
                    pass
                raise
        elif proc.poll() is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        proc.wait(timeout=2)
    # A descendant retaining stdout must not block the caller or produce a PASS.
    drained=finished.wait(timeout=max(0,min(1,deadline-time.monotonic())) if not timed_out else 1)
    with mutex:
        data=bytes(raw)
    reason=('output_limit' if overflow.is_set() else 'output_incomplete'
            if failed.is_set() or not drained else None)
    return (-1 if timed_out else proc.returncode),data,timed_out,reason


def run(root, task, check):
    from .check_import import register,start_attempt,mark_unresolved
    public=_public_stamp(root)
    require(public[1] is None,ERROR)
    home=worklog.folder(root,task)
    rel=home.relative_to(root).as_posix()
    with worklog.task_lock(root,task):
        state=worklog.completion(root,task)
        plan=worklog.latest(root,task,'plan')
        require(plan and state['map_verified'] and state['required'].get(check)=='auto'
                and state['review_digest'] and not set(state['blockers']).intersection(
                    {'different_plan','different_sources','missing_plan','missing_review',
                     'scope_review_required','concurrent_change'}),ERROR)
        spec=plan['data'].get('check_commands',{}).get(check)
        require(spec is not None,'No pre-edit command contract for this check')
        contracts(root,{check:spec},state['required'])
        command=wire(spec['argv'])
        from .handoff_bundle import safe_text
        require(safe_text(command),'Command is too long or contains sensitive text')
        ident=uuid4().hex
        generation=start_attempt(root,task,check,ident,state,plan,public)
        index=local(root,rel+'/evidence.json')
        def unresolved(reason):
            mark_unresolved(root,task,check,ident,generation,public,reason)
        try:
            deps=pins(root,spec)
            require(all(valid_sha(v) for v in deps.values()),ERROR)
        except (OSError,ValueError):
            unresolved('dependency_unavailable')
            raise
        try:
            argv=[executable(root,spec['argv'][0]),*spec['argv'][1:]]
        except (OSError,ValueError):
            unresolved('executable_unavailable')
            raise
        output=local(root,rel+'/run-'+ident+'.log')
        try:
            identity=worklog.input_identity(root)
            require(_public_stamp(root)==public and worklog.snapshot(root)==state['snapshot']
                    and worklog.input_identity(root)==identity
                    and worklog.latest(root,task,'plan')==plan
                    and worklog.digest(worklog.latest(root,task,'review'))==state['review_digest']
                    and index.read_bytes()==generation,ERROR)
        except (ValueError,OSError):
            unresolved('stale_before_launch')
            raise
        try:
            code,raw,timed_out,reason=capture(argv,root,spec['timeout'])
        except (OSError,subprocess.TimeoutExpired):
            unresolved('launch_or_supervision_failed')
            raise ValueError('Local check launch or process supervision failed; check remains unresolved') from None
        # Explicit POSIX file mode; Windows ACL and directory privacy are not
        # proven by this mode. The local store is still not an OS sandbox.
        try:
            fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_BINARY',0),0o600)
            with os.fdopen(fd,'wb') as f:
                f.write(raw)
        except OSError:
            unresolved('log_write_failed')
            raise ValueError('Local check output write failed; check remains unresolved') from None
        if reason is not None:
            unresolved(reason)
            raise ValueError('Local check '+reason+'; capped output retained, check remains unresolved')
        try:
            require(_public_stamp(root)==public and worklog.snapshot(root)==state['snapshot']
                    and worklog.input_identity(root)==identity
                    and worklog.digest(worklog.latest(root,task,'review'))==state['review_digest']
                    and worklog.latest(root,task,'plan')==plan and pins(root,spec)==deps
                    and index.read_bytes()==generation,
                    'Source or review changed during check; output retained, no current receipt')
        except (ValueError,OSError):
            unresolved('stale_after_execution')
            raise
        ok=passed(raw,code,spec['expect'],timed_out)
        observed='RUNNER_PASS' if ok else 'RUNNER_FAIL'
        artifact=local(root,rel+'/verdict-'+ident+'.txt')
        atomic_text(artifact,observed)
        receipt=dict(schema='projectmap.check.v1',task=task,check=check,kind='auto',
                     status='PASS' if ok else 'FAIL',review_digest=state['review_digest'],
                     snapshot=state['snapshot'],exit=code,command=command,observed=observed,
                     expected='RUNNER_PASS',artifact=artifact.name,artifact_sha256=sha(artifact),
                     execution=dict(schema=1,contract_digest=worklog.digest(spec),output=output.name,
                                    output_sha256=sha(output),dependencies=deps,exit=code,timed_out=timed_out))
        filename='observation-'+ident+'.json'
        atomic_text(local(root,rel+'/'+filename),wire(receipt))
        try:
            result=register(root,task,filename,local_execution=True,_lock_held=True)
        except (ValueError,OSError):
            unresolved('registration_rejected')
            raise
        return dict(result,local_runner_recorded=True,output=output.name,
                    independent_acceptance=False,execution_attested=False,
                    process_supervision='posix_group' if posix_group_available() else 'direct_process_only',
                    process_tree_attested=False)


def _comparison(root, home, task, key, plan, current):
    """Previous committed index entries, never orphaned observation files."""
    from hashlib import sha256
    archive_pattern = re.compile(r'archive-[0-9a-f]{64}\.json')
    receipt_pattern = re.compile(r'bound-[0-9a-f]{64}\.json')
    latest = None
    for archive in home.glob('archive-*.json'):
        if not archive_pattern.fullmatch(archive.name):
            continue
        try:
            archive = local(root, archive.relative_to(root).as_posix())
            if archive.stat().st_size > 2_000_000:
                continue
            raw = archive.read_bytes()
            if archive.name != 'archive-' + sha256(raw).hexdigest() + '.json':
                continue
            index = json.loads(raw)
            if index.get('schema') != 1 or index.get('task') != task:
                continue
            entry = index['checks'].get(key, {})
            name = entry.get('log', '')
            if not isinstance(name, str) or not receipt_pattern.fullmatch(name):
                continue
            path = local(root, (home / name).relative_to(root).as_posix())
            stat = path.stat()
            if stat.st_size > 128000:
                continue
            body = path.read_bytes()
            if sha256(body).hexdigest() != entry.get('sha256'):
                continue
            row = json.loads(body)
            if (isinstance(row, dict) and row.get('task') == task and row.get('check') == key
                    and name == 'bound-'+worklog.digest(row)+'.json'
                    and row.get('status') == entry.get('status')
                    and row.get('snapshot') == index.get('snapshot')
                    and row.get('review_digest') == index.get('review_digest')
                    and row.get('execution') != current['execution']
                    and worklog.valid_artifact(root,task,row)
                    and valid_execution(root, task, row, plan)):
                latest = max(latest or (), (stat.st_mtime_ns, path.name, row['status']))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return latest[-1] if latest else None


def advice(root,task):
    """Dependency hints only. Changed/unknown snapshots never inherit PASS."""
    require(_public_stamp(root)[1] is None,ERROR)
    plan=worklog.latest(root,task,'plan')
    worklog.require_visible_history(root,[plan])
    specs=plan['data'].get('check_commands',{}) if plan else {}
    home=worklog.folder(root,task)
    rel=home.relative_to(root).as_posix()
    index=local(root,rel+'/evidence.json')
    rows={}
    if index.is_file() and index.stat().st_size<4_000_000:
        rows=json.loads(index.read_bytes()).get('checks',{})
    state=worklog.completion(root,task)
    result=[]
    for key,spec in sorted(specs.items()):
        status='UNKNOWN_DEPENDENCIES'
        history={}
        row=rows.get(key,{})
        if row.get('reason') in ('dependency_unavailable','executable_unavailable','launch_or_supervision_failed',
                                 'stale_after_execution','registration_rejected','log_write_failed'):
            history['unresolved_reason']=row['reason']
        name=row.get('log','')
        if isinstance(name,str) and re.fullmatch(r'bound-[a-f0-9]{64}\.json',name):
            path=local(root,rel+'/'+name)
            if path.is_file() and path.stat().st_size<128000 and sha(path)==row.get('sha256'):
                receipt=json.loads(path.read_bytes())
                if receipt.get('task')==task and receipt.get('check')==key and valid_execution(root,task,receipt,plan):
                    now=pins(root,spec)
                    old=receipt['execution']['dependencies']
                    prior=_comparison(root,home,task,key,plan,receipt)
                    history=dict(last_recorded=receipt['status'],previous_recorded=prior,
                                 changed_inputs=sorted(p for p in old if old[p]!=now.get(p)),
                                 transition=(prior+'->'+receipt['status']) if prior else None)
                    status=('DEPENDENCY_CHANGED' if now!=old else 'DECLARED_DEPENDENCIES_UNCHANGED' if old else 'UNKNOWN_DEPENDENCIES')
        result.append(dict(check=key,dependency_status=status,current_status=state['statuses'].get(key,'NOT RUN'),
                           rerun_required=state['statuses'].get(key)!='PASS' or not state['log_receipts'].get(key,{}).get('runner_recorded'),
                           dependency_coverage_proven=False, **history))
    result.sort(key=lambda r:(not r['rerun_required'],r['dependency_status']!='DEPENDENCY_CHANGED',r['check']))
    return dict(task=task,checks=result,advisory=True,release_authorized=False)
