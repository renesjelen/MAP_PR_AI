"""Register a supplied observation. No execution of commands or model claims."""
from . import worklog
from .release import require, valid_sha
from .freshness import atomic_text, local, sha
from .structured_report import _parse, wire
from contextlib import nullcontext
import hashlib
import os
import tempfile
from pathlib import Path
from .scope import _public_stamp

ERROR='Observation is not bound to the current unscoped review'


def atomic_evidence(path, text):
    """Flush the new index file before atomic replacement (POSIX directory too)."""
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',newline='',dir=path.parent,delete=False) as out:
        temporary=Path(out.name)
        try:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary,path)
        if os.name!='nt':
            fd=os.open(path.parent,os.O_RDONLY|getattr(os,'O_DIRECTORY',0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        temporary.unlink(missing_ok=True)


def archive_index(root,home,current):
    if current is None:
        return
    archive=local(root,home+'/archive-'+hashlib.sha256(current).hexdigest()+'.json')
    if not archive.exists():
        atomic_evidence(archive,current.decode('utf8'))
    require(archive.read_bytes()==current,ERROR)


def start_attempt(root,task,check,ident,state,plan,public):
    """Called under task_lock, before resolving/launching the executable.

    A crash or launch failure after this point cannot inherit earlier PASS.
    """
    home=worklog.folder(root,task).relative_to(root).as_posix()
    dest=local(root,home+'/evidence.json')
    current=dest.read_bytes() if dest.is_file() else None
    base=dict(schema=1,task=task,review_digest=state['review_digest'],snapshot=state['snapshot'])
    data=dict(base,checks={})
    if current is not None:
        old=_parse(current.decode('utf-8-sig'))
        require(isinstance(old,dict) and isinstance(old.get('checks'),dict),ERROR)
        if all(old.get(k)==v for k,v in base.items()):
            data=old
    archive_index(root,home,current)
    data['checks'][check]=dict(kind='auto',status='NOT RUN',attempt=ident,reason='runner_attempt_started')
    body=wire(data)
    require(len(body.encode())<2_000_000 and _public_stamp(root)==public
            and worklog.snapshot(root)==state['snapshot']
            and worklog.latest(root,task,'plan')==plan
            and worklog.digest(worklog.latest(root,task,'review'))==state['review_digest']
            and (dest.read_bytes() if dest.is_file() else None)==current,ERROR)
    atomic_evidence(dest,body)
    return body.encode('utf8')


def mark_unresolved(root,task,check,ident,generation,public,reason):
    """Best effort typed failure on the same pending generation, never a PASS."""
    require(reason in {'dependency_unavailable','executable_unavailable','stale_before_launch',
                       'launch_or_supervision_failed','log_write_failed','output_limit',
                       'output_incomplete','stale_after_execution','registration_rejected'},ERROR)
    try:
        dest=local(root,worklog.folder(root,task).relative_to(root).as_posix()+'/evidence.json')
        if _public_stamp(root)!=public or not dest.is_file() or dest.read_bytes()!=generation:
            return False
        data=_parse(generation.decode('utf8'))
        row=data['checks'][check]
        if row.get('attempt')!=ident or row.get('status')!='NOT RUN':
            return False
        row['reason']=reason
        if _public_stamp(root)!=public or dest.read_bytes()!=generation:
            return False
        atomic_evidence(dest,wire(data))
        return True
    except (OSError,ValueError,TypeError,KeyError):
        # The prior NOT RUN remains; the caller reports the failure category.
        return False


def register(root,task,filename,*,local_execution=False,_lock_held=False):
    from .handoff_bundle import safe_text
    import re
    public=_public_stamp(root)
    require(public[1] is None,ERROR)
    home=worklog.folder(root,task).relative_to(root).as_posix()
    require(isinstance(filename,str) and filename.endswith('.json') and
            '/' not in filename and '\\' not in filename and ':' not in filename
            and re.fullmatch(r'observation-[A-Za-z0-9_-]{1,72}\.json',filename),ERROR)
    src=local(root,home+'/'+filename)
    require(src.is_file() and src.stat().st_size<=128000,ERROR)
    raw=src.read_bytes()
    receipt=_parse(raw.decode('utf-8-sig'))
    require(isinstance(receipt,dict) and set(receipt)=={
        'schema','task','check','kind','status','review_digest','snapshot','exit',
        'command','observed','expected','artifact','artifact_sha256'} | ({'execution'} if local_execution else set()),ERROR)
    require(receipt['schema']=='projectmap.check.v1' and receipt['task']==task
            and receipt['kind']=='auto' and isinstance(receipt['check'],str)
            and all(safe_text(receipt[k]) for k in ('command','observed','expected'))
            and type(receipt['exit']) is int and valid_sha(receipt['artifact_sha256']),ERROR)
    result='PASS' if receipt['exit']==0 and receipt['observed']==receipt['expected'] else 'FAIL'
    require(receipt['status']==result and worklog.valid_artifact(root,task,receipt),ERROR)
    require(not _lock_held or local_execution,ERROR)
    with (nullcontext() if _lock_held else worklog.task_lock(root,task)):
        state=worklog.completion(root,task)
        plan=worklog.latest(root,task,'plan')
        check=receipt['check']
        require(state['map_verified'] and state['required'].get(check)=='auto'
                and state['review_digest'] and state['review_digest']==receipt['review_digest']
                and state['snapshot']==receipt['snapshot']
                and not set(state['blockers']).intersection({'different_plan','different_sources',
                    'missing_plan','missing_review','scope_review_required','concurrent_change'}),ERROR)
        # Do not let a rejected legacy observation replace a contracted proof.
        require(local_execution or check not in (plan or {}).get('data',{}).get('check_commands',{}),ERROR)
        if local_execution:
            from .check_runner import valid_execution,pins
            require(valid_execution(root,task,receipt,plan)
                    and pins(root,plan['data']['check_commands'][check])==receipt['execution']['dependencies'],ERROR)
        dest=local(root,home+'/evidence.json')
        current=dest.read_bytes() if dest.is_file() else None
        base=dict(schema=1,task=task,review_digest=state['review_digest'],snapshot=state['snapshot'])
        data=dict(base,checks={})
        if current is not None:
            old=_parse(current.decode('utf-8-sig'))
            require(isinstance(old,dict) and isinstance(old.get('checks'),dict),ERROR)
            if all(old.get(k)==v for k,v in base.items()):
                data=old
        if local_execution:
            ident=filename.removeprefix('observation-').removesuffix('.json')
            previous=data['checks'].get(check,{})
            require(re.fullmatch(r'[a-f0-9]{32}',ident)
                    and previous.get('attempt')==ident and previous.get('status')=='NOT RUN'
                    and receipt['execution']['output']=='run-'+ident+'.log'
                    and receipt['artifact']=='verdict-'+ident+'.txt',ERROR)
        # Preserve the old evidence index even when a new review replaces it.
        archive_index(root,home,current)
        body=wire(receipt)
        name='bound-'+worklog.digest(receipt)+'.json'
        stored=local(root,home+'/'+name)
        if not stored.exists():
            atomic_text(stored,body)
        require(stored.read_bytes()==body.encode('utf8'),ERROR)
        data['checks'][check]=dict(kind='auto',status=result,log=name,sha256=sha(stored))
        output=wire(data)
        require(len(output.encode())<2_000_000 and _public_stamp(root)==public
                and src.read_bytes()==raw and worklog.valid_artifact(root,task,receipt)
                and worklog.snapshot(root)==state['snapshot']
                and worklog.latest(root,task,'plan')==plan
                and worklog.digest(worklog.latest(root,task,'review'))==state['review_digest']
                and (not local_execution or (valid_execution(root,task,receipt,plan)
                    and pins(root,plan['data']['check_commands'][check])==receipt['execution']['dependencies']))
                and (dest.read_bytes() if dest.exists() else None)==current,ERROR)
        try:
            atomic_evidence(dest,output)
            after=worklog.completion(root,task)
            require(result!='PASS' or after['log_receipts'].get(check,{}).get('bound'),ERROR)
            require(_public_stamp(root)==public and after['review_digest']==state['review_digest']
                    and 'concurrent_change' not in after['blockers']
                    and after['statuses'].get(check)==result,ERROR)
        except BaseException:
            # Never restore an old PASS. If our generation was published but
            # failed its recheck, withdraw only that generation under the lock.
            if dest.is_file() and dest.read_bytes()==output.encode('utf8'):
                data['checks'][check]=dict(kind='auto',status='NOT RUN',reason='publication_recheck_failed')
                atomic_evidence(dest,wire(data))
            raise
        return dict(check=check,recorded=result,log_sha256=sha(stored),
                    outstanding=after['blockers'],executed_by_importer=False,local_runner_recorded=local_execution,
                    release_authorized=False)
