"""Derived, immutable machine-first handoff. No tool/command is executed from a record.

The scope workflow owns authorization. This module does not read scoped private
records or widen scope. It obtains existing guarded, unpaged structured views.
"""
from __future__ import annotations
import hashlib
import html
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote
from . import worklog
from .config import load_config_public
from .freshness import local, digest_or_none, RECEIPT, PRIMARY_PENDING, verify_public
from .knowledge import allowed, SECRET
from .release import require, read_json, valid_sha
from .scope import authority, _public_stamp

STORE = '.projectmap/private-sessions/handoff-bundles'
ERROR = 'Handoff evidence unavailable, changed or outside current authority; resume and verify the current task'
MAX_BYTES = 12_000_000
NOTE_KINDS = frozenset(('goal','constraint','hypothesis','failed_hypothesis','question','risk','last_result','next_effect','decision','rejected_option','rejection_reason'))
RENDERED = ('handoff.json','handoff.md','handoff.html')


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def bytehash(raw):return hashlib.sha256(raw).hexdigest()


def safe_text(value):
    # Explicit, bounded authored text only. Never copy logs, conversation or raw
    # source bodies. A secret-shaped value is withheld rather than rewritten.
    if not isinstance(value,str) or not value.strip() or len(value)>2000 or SECRET.search(value):return None
    if any(ord(c)<32 and c not in '\n\t' for c in value):return None
    return value


def note_refs(root, rows):
    """Store references in the existing unscoped handoff record, never prose/body."""
    from .context import tracked_files
    cfg=load_config_public(root)
    require(authority(root,cfg) is None,ERROR)
    visible=set(tracked_files(root,config=cfg))
    require(isinstance(rows,list) and len(rows)<=64,ERROR)
    result=[]
    for r in rows:
        require(isinstance(r,dict) and set(r)=={'kind','path','line','sha256'} and r['kind'] in NOTE_KINDS and
                allowed(r['path']) and r['path'] in visible and type(r['line']) is int and r['line']>0 and valid_sha(r['sha256']),ERROR)
        path=local(root,r['path']);require(path.stat().st_size<=2_000_000,ERROR)
        raw=path.read_bytes();require(bytehash(raw)==r['sha256'].lower(),ERROR)
        lines=raw.decode('utf-8-sig').splitlines();require(r['line']<=len(lines) and safe_text(lines[r['line']-1]) is not None,ERROR)
        result.append(dict(r,sha256=r['sha256'].lower()))
    require(len({worklog.digest(r) for r in result})==len(result),ERROR)
    return result


def _git(root, args):
    # Fixed read-only Git operations; no project execution or commit metadata text.
    try:
        env=dict(os.environ,GIT_OPTIONAL_LOCKS='0',GIT_TERMINAL_PROMPT='0',GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_CEILING_DIRECTORIES=str(root.parent))
        p=subprocess.run(['git','-C',str(root),*args],stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=10,env=env)
        return p.stdout.decode('utf8').strip()
    except (OSError,ValueError,subprocess.SubprocessError):return None


def git_basis(root,scoped):
    head=_git(root,['rev-parse','HEAD']);tree=_git(root,['rev-parse','HEAD^{tree}']);branch=_git(root,['symbolic-ref','--quiet','HEAD'])
    valid=lambda s: s if isinstance(s,str) and re.fullmatch('[0-9a-f]{40,64}',s) else None
    # Branch names may contain unrelated/private identifiers. Keep an opaque
    # branch identity under scope, and no global status listing in either mode.
    return dict(head=valid(head),tree=valid(tree),branch=bytehash(branch.encode()) if scoped and branch else branch if safe_text(branch) else None,
                branch_kind='opaque_scope_branch' if scoped and branch else 'symbolic' if branch else 'detached_or_unknown')


def _worktree_git(root,args):
    # Git diff/status can consult configured external filters/fsmonitor. Use a
    # separate scrubbed environment; callers reject local include/filter config
    # before diff. Never execute a project hook or external diff/textconv.
    try:
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_OPTIONAL_LOCKS='0',GIT_TERMINAL_PROMPT='0',GIT_CONFIG_NOSYSTEM='1',
                   GIT_CONFIG_GLOBAL=os.devnull,GIT_CEILING_DIRECTORIES=str(root.parent))
        p=subprocess.run(['git','-C',str(root),'-c','core.fsmonitor=false','--literal-pathspecs',*args],
                         stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=10,env=env)
        return p.stdout.decode('utf8')
    except (OSError,ValueError,subprocess.SubprocessError):return None


def _worktree_vs_head(root,files,revision,scoped):
    # Separate Git net/staged/unstaged changes from graph freshness. Never read a
    # global path list or expose scope-hidden Git metadata. Current visible files
    # only: deleted/outside-visible paths and hunk attribution remain unknown.
    unknown=dict(status='UNKNOWN',reason='active_scope' if scoped else 'git_unavailable',
                 coverage='current_visible_allowed_paths_only',attribution='UNKNOWN',approval='UNKNOWN')
    if scoped or not revision['head']:return unknown
    # Config includes/filters may execute or read outside the workspace. Do not
    # inspect their values or resolve them; refuse this optional observation.
    keys=_worktree_git(root,['config','--local','--no-includes','--name-only','--list'])
    if keys is None or any(k.lower().startswith(('include','filter.')) for k in keys.splitlines()):
        return dict(unknown,reason='git_external_configuration_unverified')
    top=_worktree_git(root,['rev-parse','--show-toplevel']);head=_worktree_git(root,['rev-parse','HEAD'])
    if not top or not head or Path(top.strip()).resolve()!=root or head.strip()!=revision['head']:return unknown
    paths=sorted(p for p in files if allowed(p)); total=len(paths);paths=paths[:1024]
    result={k:set() for k in ('net_changed','staged_changed','unstaged_changed','untracked')}
    specs={'net_changed':['diff','--no-ext-diff','--no-textconv','--no-renames','--name-only','-z','HEAD'],
           'staged_changed':['diff','--cached','--no-ext-diff','--no-textconv','--no-renames','--name-only','-z','HEAD'],
           'unstaged_changed':['diff','--no-ext-diff','--no-textconv','--no-renames','--name-only','-z'],
           'untracked':['ls-files','--others','--exclude-standard','-z']}
    for i in range(0,len(paths),32):
        chunk=paths[i:i+32];permitted=set(chunk)
        for k,args in specs.items():
            value=_worktree_git(root,[*args,'--',*chunk])
            if value is None:return unknown
            observed=set(value.split('\0'))-{''}
            if not observed<=permitted:return unknown
            result[k].update(observed)
    if _worktree_git(root,['config','--local','--no-includes','--name-only','--list'])!=keys:return unknown
    return dict(status='OBSERVED_VISIBLE' if total==len(paths) else 'PARTIAL_VISIBLE_LIMIT',
                coverage='current_visible_allowed_paths_only',examined=len(paths),eligible=total,
                attribution='UNKNOWN',approval='UNKNOWN',whole_worktree_clean='UNKNOWN',
                **{k:sorted(v) for k,v in result.items()})


def _guard(root,public):
    require(_public_stamp(root)==public,ERROR)


def _checked(check,read,*args,**kwargs):
    check()
    try:return read(*args,**kwargs)
    finally:check()


def _position(root,task):
    cfg=load_config_public(root);scope=authority(root,cfg)
    namespace=scope.digest if scope else 'unscoped'
    # Authority is selected before any previous bundle is opened. No fallback.
    return local(root,STORE+'/'+namespace+'/'+worklog.identifier(task)),scope,cfg


def _view(g,name,args):
    from .workflow import dispatch
    from .scope import guard_call
    from .workflow import registration
    return json.loads(guard_call(g.root,name,args,registration(name),lambda:g.guarded(lambda g,a:dispatch(name,g,a),args,workflow=True)))


def _base(root,g,scope,cfg):
    from .continuity import inputs
    if scope:
        from .scope_workflow import basis
        _,actual,_,value,_=basis(g);require(actual==scope,ERROR)
        files=value['snapshot']; meta=value['config_sha256'];graph=value['graph_sha256'];receipt=value['receipt_sha256']
    else:
        input_state=inputs(root,cfg); files=input_state['files'];meta=worklog.digest(input_state['metadata'])
        graph=digest_or_none(local(root,cfg.graph));receipt=digest_or_none(local(root,RECEIPT))
    require(not local(root,PRIMARY_PENDING).is_file(),ERROR)
    revision=git_basis(root,scope is not None)
    # Any dirty/changed source makes the graph receipt historic, not a proof.
    verified=bool(verify_public(root).get('ok'))
    g.reload();indexed=g.data.get('source',{}).get('git_head')
    if revision['head']!=indexed:verified=False
    graph_files={n['path']:n.get('content_sha256') for n in g.data.get('nodes',[]) if n.get('kind')=='file'}
    delta={k:sorted(v) for k,v in {'added':set(files)-set(graph_files),'removed':set(graph_files)-set(files),
              'modified':{p for p in set(files)&set(graph_files) if files[p]!=graph_files[p]}}.items()}
    if scope:
        require(set(files)==set(scope.pins) and set(graph_files)<=set(scope.pins),ERROR)
        require(g.data.get('source',{}).get('authority',{}).get('digest')==scope.digest,ERROR)
    return dict(authority=scope.digest if scope else None,scope_limited=bool(scope),graph_sha256=graph,receipt_sha256=receipt,
                visible_inputs_sha256=worklog.digest(files),metadata_sha256=meta,git=revision,indexed_head=indexed,
                map_verified=verified,dirty=delta,dirty_basis='indexed_snapshot_delta',
                worktree_vs_head=_worktree_vs_head(root,files,revision,scope is not None)),files


def _next(state,task,verified):
    tool=state.get('next_tool')
    allowed={'task_prepare','task_resume','change_context','change_review','task_complete','project_health','regression_plan','context_many'}
    if not verified:tool='project_health'
    if tool not in allowed:tool='task_resume'
    args={'task':task} if tool in {'task_prepare','task_resume','change_context','change_review','task_complete'} else {}
    if tool=='context_many':
        queries=state.get('plan',{}).get('queries',[])
        if queries and len(queries)<=16:args={'queries':queries}
        else:tool='task_resume';args={'task':task}
    effects={'task_prepare':'Inspect task boundaries and required checks; no changes or approval.',
             'task_resume':'Re-read current task record and unresolved obligations.', 'change_context':'Inspect unresolved changes and required checks.',
             'change_review':'Compare current changes with the original plan; inspect outside-plan paths before any action.',
             'task_complete':'Check evidence receipts; no release approval or test execution.',
             'project_health':'Check current graph, source and authority before trusting prior assertions.',
             'regression_plan':'Inspect affected paths and suggested checks; no tests executed.',
             'context_many':'Inspect the saved queries and source relations; no changes.'}
    return dict(tool=tool,args=args,expected_effect=effects[tool],execution='advisory_read_only',stop_rule='Stop on stale, ambiguous, missing or denied evidence; do not auto-execute.')


def _claim(row,files,verified):
    p=row['source_proof'];require(p['source'] in files and p['declaration'] in files,ERROR)
    current=verified and files[p['source']]==p['source_sha256'] and files[p['declaration']]==p['declaration_sha256']
    return dict(id=row['id'],kind=row['kind'],text=safe_text(row['text']) if current else None,origin='declared_pinned_source',
                currentness='CURRENT_DECLARATION' if current else 'HISTORIC',reason=None if current else 'source_or_receipt_changed',
                source_proof=p,paths=row['paths'],checks=row['checks'],required=row['required'],enforced=False,approval='UNKNOWN')


def _proposal_refs(root,task,files,verified):
    # Unscoped only. References, not prose, decisions, or inferred authority.
    result=[]
    for entry in worklog.proposals(root,task,visible_only=True):
        data=entry['data'];source=data.get('source');pin=data.get('source_sha256')
        if data.get('status')!='proposed' or not allowed(source) or source not in files:continue
        current=verified and valid_sha(pin) and files[source]==pin
        result.append(dict(record_digest=worklog.digest(entry),source=source,
                           source_sha256=pin if valid_sha(pin) else None,status='proposed',
                           currentness='CURRENT_REFERENCE' if current else 'HISTORIC' if valid_sha(pin) else 'UNKNOWN',
                           approval='UNKNOWN',approval_blocker='proposal_does_not_establish_owner_approval',
                           enforced=False,business_rule_verified=False))
    return result


def assemble(root,task):
    """No writes. Use the existing guarded unabridged continuation, never an old brief receipt."""
    from .mcp_server import Graph
    public=_public_stamp(root)
    home,scope,cfg=_position(root,task);_guard(root,public);require(scope==public[1],ERROR)
    g=Graph(root,local(root,cfg.graph),lazy=True)
    before,files=_base(root,g,scope,cfg)
    state=_view(g,'task_resume',{'task':task}); start=_view(g,'agent_start',{'task':task})
    require(state.get('stage')!='choose_task' and state.get('task') in (task,None),ERROR)
    verified=before['map_verified']; facts=[]; decisions=[]; constraints=[]; goals=[];notes=[]; handoff_id=None; record_ids={}
    decision_proposals=[]; native_blockers=[]
    for part in ('plan','review','handoff'):
        row=state.get(part)
        if row:
            record_ids[part]=row.get('record_id') or row.get('digest')
            proof=row.get('proof',{})
            for w in proof.get('witnesses',[]):
                require(w['path'] in files and w['via'] in files,ERROR)
                valid=verified and row.get('source_relation') in ('CURRENT_PINNED','REVERIFIED_CURRENT') and files[w['path']]==w['source_sha256'] and proof['graph_sha256']==before['graph_sha256'] and proof['receipt_sha256']==before['receipt_sha256']
                facts.append(dict(id=worklog.digest([part,record_ids[part],w]),kind='static_relation',claim_class='INFERRED' if w['inferred'] else 'STATIC_LINK',
                                  reference=w,graph_sha256=proof['graph_sha256'],receipt_sha256=proof['receipt_sha256'],
                                  currentness='CURRENT_SNAPSHOT' if valid else 'HISTORIC',reason=None if valid else 'source_graph_or_receipt_changed',
                                  recheck={'tool':'change_context','args':{'task':task}}))
    if scope:
        require(state.get('authority')==scope.digest and start.get('authority')==scope.digest,ERROR)
        # Stage2 already validates the exact active declared source and its lines.
        for field,target in [('goals',goals),('constraints',constraints),('decisions',decisions)]:
            target.extend(_claim(x,files,verified) for x in start.get(field,[]))
        checks=[]
        for r in state.get('checks',[]):
            status=r['status'];current=verified and status not in ('UNKNOWN','CONFLICT')
            checks.append(dict(id=r['id'],kind=r['kind'],status=status if current else 'UNKNOWN',recorded_status=status,
                               proof=r['proof'],source_relation='CURRENT_OBSERVATION' if current else 'UNKNOWN_OR_HISTORIC',business_rule_verified=False))
        dirty_review=state.get('review',{})
        if state.get('stage')!='verify':
            native_blockers.append('scope_review_not_current')
        history='current_active_scope_only'
    else:
        from .workflow import policy,match
        from .memory import view,read as memory_read
        plan=state.get('plan',{});paths=set(plan.get('requested',[]))
        # No global memory search for task without explicit paths. Only existing
        # project policy and approved/rejected source records linked to task paths.
        if paths:
            for k,r in match(policy(root),paths)['rules'].items():
                constraints.append(dict(id=k,origin='accepted_workflow_rule',text=safe_text(r['text']),reason=safe_text(r['why']),source=r['source'],
                                        source_sha256=files.get(r['source']),checks=r.get('checks',[]),level=r['level'],currentness='CURRENT_DECLARATION' if verified else 'UNVERIFIED'))
            events,_=memory_read(root); decision_events={r['data']['id']:r['digest'] for r in events if r['data']['action'] in ('accept','reject','retire','reopen')}
            offset=0
            while True:
                page=view(root,dict(paths=sorted(paths),offset=offset,limit=100))
                for r in page['items']:
                    if r['kind']!='decision' or r['status'] not in ('accepted','rejected','retired'):continue
                    decisions.append(dict(id=r['id'],origin='memory_decision',status=r['status'],summary=safe_text(r['summary']),reason=safe_text(r.get('decision_reason')),source=r['source'],source_sha256=r['source_sha256'],
                                          decision_at=r.get('decided_at'),event_digest=decision_events.get(r['id']),currentness='CURRENT_REFERENCE' if r['source_current'] and verified else 'HISTORIC',checks=r['checks']))
                if page['next_offset'] is None:break
                offset=page['next_offset'];require(offset<10000,ERROR)
        # Existing full plan/review stored data carries exact graph and dependency
        # witnesses; use only typed link fields, never opaque regression text.
        for kind in ('plan','review'):
            entry=worklog.latest(root,task,kind)
            if not entry:continue
            worklog.require_visible_history(root,[entry])
            record_ids[kind]=worklog.digest(entry)
            data=entry['data']; graph_hash=data.get('graph_sha256')
            for snapshot,tree in sorted(data.get('regression',{}).get('impact',{}).items()):
                for path,link in sorted(tree.items()):
                    if not link.get('distance') or path not in files or link.get('via') not in files:continue
                    ref=dict(snapshot=snapshot,path=path,via=link['via'],relation=link.get('relation'),line=link.get('line'),distance=link['distance'],inferred=bool(link.get('inferred')))
                    # No old per-link source hash is stored by I6. The checkpoint
                    # gives exact source and via hashes, never fabricate a proof.
                    from .continuity import previous
                    old=previous(root,entry) or {};oldfiles=old.get('files',{})
                    hashes={x:oldfiles.get(x) for x in (path,link['via'])}
                    valid=verified and graph_hash==before['graph_sha256'] and all(h and files.get(x)==h for x,h in hashes.items())
                    facts.append(dict(id=worklog.digest([kind,record_ids[kind],ref]),kind='static_relation',claim_class='INFERRED' if ref['inferred'] else 'STATIC_LINK',reference=ref,source_hashes=hashes,graph_sha256=graph_hash,currentness='CURRENT_SNAPSHOT' if valid else 'HISTORIC',reason=None if valid else 'source_graph_or_checkpoint_changed',recheck={'tool':'change_context','args':{'task':task}}))
        notes=state.get('transfer_index',{}).get('references',[])
        handoff_id=state.get('transfer_index',{}).get('records',{}).get('handoff')
        require(handoff_id==record_ids.get('handoff'),ERROR)
        decision_proposals=_proposal_refs(root,task,files,verified)
        goals.extend(r for r in notes if r['kind']=='goal');constraints.extend(r for r in notes if r['kind']=='constraint')
        review=state.get('review',{}); required=dict(plan.get('required',{}));required.update(review.get('required',{}));statuses=review.get('checks',{})
        native_blockers=list(review.get('blockers',[]))
        last=state.get('handoff',{})
        if last and review and last.get('at','') < review.get('at',''):
            native_blockers.append('handoff_predates_review')
        checks=[dict(id=k,kind=v,status=statuses.get(k,'NOT RUN') if verified and not {'different_sources','different_plan'}.intersection(native_blockers) else 'UNKNOWN',recorded_status=statuses.get(k,'NOT RUN'),
                     proof=review.get('log_receipts',{}).get(k),business_rule_verified=False) for k,v in sorted(required.items())]
        dirty_review=state.get('change_context',{});history='unscoped_worklog'
    # No raw prose, tool responses, source bodies, unverified claim assertions,
    # old task IDs from another authority or invented task goals enter here.
    current,bfiles=_base(root,g,scope,cfg);assertion=(_view(g,'task_resume',{'task':task})==state and _view(g,'agent_start',{'task':task})==start)
    require(current==before and bfiles==files and assertion,ERROR)
    if not scope:require(_proposal_refs(root,task,files,verified)==decision_proposals,ERROR)
    _guard(root,public)
    blockers=list(dict.fromkeys([r['id'] for r in checks if r['status']!='PASS']+native_blockers))
    if not record_ids.get('plan'):blockers.append('missing_plan')
    if not record_ids.get('review'):blockers.append('missing_review')
    scope_pending=dirty_review.get('scope_review');
    if isinstance(scope_pending,dict):scope_pending=scope_pending.get('status')
    if scope_pending=='required':blockers.append('scope_review_required')
    if not verified:blockers.append('map_not_verified')
    cutoff = None if scope else state.get('transfer_index',{}).get('checkpoint_cutoff')
    payload=dict(schema=1,task=task,basis=before,decision_references=[dict(r,approval='UNKNOWN') for r in notes if r['kind'] in ('decision','rejected_option','rejection_reason')],stage=state.get('stage','UNKNOWN'),history=history,record_ids=record_ids,
                authored_reference_record=handoff_id,goals=goals or [{'status':'UNKNOWN'}],constraints=constraints,
                decisions=decisions,decision_proposals=decision_proposals,verified_facts=facts,checks=checks,blockers=list(dict.fromkeys(blockers)),
                hypotheses=[r for r in notes if r['kind'] in ('hypothesis','failed_hypothesis')],
                questions=[r for r in notes if r['kind']=='question'],risks=[r for r in notes if r['kind']=='risk'],
                last_result=[r for r in notes if r['kind']=='last_result'] or [{'status':'UNKNOWN'}],
                next_effect_refs=[r for r in notes if r['kind']=='next_effect'],next_safe_step=_next(state,task,verified),
                source_relation='CURRENT_WORKSPACE' if verified else 'UNVERIFIED_WORKSPACE',
                unknown_fields=[k for k,v in [('goal',goals),('constraints',constraints),('decisions',decisions),('facts',facts),('hypotheses',[r for r in notes if r['kind'] in ('hypothesis','failed_hypothesis')]),('questions',[r for r in notes if r['kind']=='question']),('risks',[r for r in notes if r['kind']=='risk'])] if not v],
                release_authorized=False,tests_executed=False,business_rule_verified=False)


    from .transfer import assess
    if cutoff is not None:payload['checkpoint_cutoff']=cutoff
    payload['transfer']=assess(payload)
    return payload


def render(payload):
    """All three projections are deterministic and equivalent: JSON payload is
    the sole source. HTML contains no network dependencies or executable data."""
    generation=worklog.digest(payload); body=dict(generation=generation,**payload)
    machine=(json.dumps(body,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+'\n').encode('utf8')
    # Use fenced JSON instead of evaluating authored Markdown directives. Fence
    # length selected from the actual content so arbitrary prose cannot escape.
    text=machine.decode('utf8');fence='`'*(max([2]+[len(x) for x in re.findall(r'`+',text)])+1)
    refs=set()
    for group in ('goals','constraints','decisions','decision_proposals','hypotheses','questions','risks','last_result','next_effect_refs','verified_facts'):
        for row in payload.get(group,[]):
            if not str(row.get('currentness','')).startswith('CURRENT'):continue
            ref=row.get('source_proof') or row.get('reference') or row
            path=ref.get('source') or ref.get('path');line=ref.get('line')
            if allowed(path):refs.add((path,line if type(line) is int and line>0 else None))
    links=[];html_links=[]
    for path,line in sorted(refs,key=lambda x:(x[0],x[1] or 0)):
        url='../../../../../../'+quote(path,safe='/')+('#L'+str(line) if line else '')
        # Label is fixed and escaped URL contains path; no active Markdown prose.
        links.append('- [Source]('+url+')')
        html_links.append('<li><a href="'+html.escape(url,quote=True)+'">'+html.escape(path+(':'+str(line) if line else ''))+'</a></li>')
    md=('# Machine handoff\n\nGeneration: `'+generation+'`\n\n'+'\n'.join(links)+'\n\n'+fence+'json\n'+text+fence+'\n').encode('utf8')
    page=('<!doctype html><html lang="en"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src &apos;none&apos;; style-src &apos;unsafe-inline&apos;"><title>Machine handoff</title><style>body{font:16px sans-serif;max-width:95ch;margin:2rem auto}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#eee;padding:1rem}</style><h1>Machine handoff</h1><p>Generation: '+generation+'</p><ul>'+''.join(html_links)+'</ul><pre id="payload">'+html.escape(text)+'</pre></html>').encode('utf8')
    result=dict(zip(RENDERED,(machine,md,page)));require(all(len(v)<=MAX_BYTES for v in result.values()),ERROR)
    return generation,result


def _write(path,data):
    with path.open('xb') as f:f.write(data);f.flush();os.fsync(f.fileno())


def _flush_dir(path):
    # Windows does not allow ordinary Python directory handles; atomic replace
    # still prevents mixed readers, power-loss durability is not claimed there.
    if os.name=='nt':return
    fd=os.open(str(path),os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)


def _manifest(generation,files):return dict(schema=1,generation=generation,artifacts={k:bytehash(v) for k,v in files.items()})


def _read_pointer(home,check=lambda:None):
    path=home/'current.json'
    check()
    if not path.exists():
        check();return None
    require(path.is_file() and path.resolve()==path and path.stat().st_size<=4096,ERROR)
    p=_checked(check,read_json,path);require(isinstance(p,dict) and set(p)=={'schema','generation','manifest_sha256','checksum'} and p['schema']==1 and valid_sha(p['generation']) and valid_sha(p['manifest_sha256']) and p['checksum']==worklog.digest({k:v for k,v in p.items() if k!='checksum'}),ERROR)
    return p


def read_generation(home,pointer,check=lambda:None):
    check()
    folder=home/pointer['generation']; require(folder.resolve()==folder and folder.is_dir(),ERROR)
    manifest_path=folder/'manifest.json'; require(manifest_path.resolve()==manifest_path and manifest_path.is_file() and manifest_path.stat().st_size<=4096,ERROR)
    raw=_checked(check,manifest_path.read_bytes);require(bytehash(raw)==pointer['manifest_sha256'],ERROR);manifest=_checked(check,read_json,manifest_path)
    require(isinstance(manifest,dict) and set(manifest)=={'schema','generation','artifacts'} and manifest['schema']==1 and manifest['generation']==pointer['generation'] and set(manifest['artifacts'])==set(RENDERED),ERROR)
    files={}
    for name in RENDERED:
        p=folder/name;require(p.resolve()==p and p.is_file() and p.stat().st_size<=MAX_BYTES,ERROR)
        files[name]=_checked(check,p.read_bytes);require(bytehash(files[name])==manifest['artifacts'][name],ERROR)
    body=_checked(check,read_json,folder/'handoff.json');gen=body.pop('generation');require(gen==pointer['generation'],ERROR)
    computed,expected=render(body);require(computed==gen and files==expected,ERROR)
    check();return body


def publish(root,task,*,fault=None):
    """Only explicit local CLI writes. Fault hook for isolated tests, not CLI/MCP."""
    from .following import exclusive
    public=_public_stamp(root);check=lambda:_guard(root,public)
    home,scope,_=_position(root,task);check();require(scope==public[1],ERROR)
    home.mkdir(parents=True,exist_ok=True);check()
    with exclusive(root,lock_path=(home/'writer.lock').relative_to(root).as_posix()):
        check();payload=assemble(root,task);check()
        require(payload.get('checkpoint_cutoff',{}).get('status') not in ('STALE','UNAVAILABLE'),
                'Checkpoint cutoff changed; save a new explicit checkpoint before publishing')
        require(payload['basis']['authority']==(scope.digest if scope else None) and (scope is None or payload['basis']['map_verified']),ERROR)
        generation,files=render(payload);prior=_read_pointer(home,check)
        if prior:
            old=read_generation(home,prior,check)
            if prior['generation']==generation:
                require(old==payload and assemble(root,task)==payload,ERROR);check()
                return {'status':'UNCHANGED','generation':generation,'transfer':payload['transfer'],'artifacts':{n:(home/generation/n).relative_to(root).as_posix() for n in RENDERED},'release_authorized':False}
        folder=home/generation;manifest=_manifest(generation,files); raw=(canonical(manifest)+'\n').encode('utf8')
        pointer_body=dict(schema=1,generation=generation,manifest_sha256=bytehash(raw)); pointer=dict(pointer_body,checksum=worklog.digest(pointer_body))
        if not folder.exists():
            tmp=Path(tempfile.mkdtemp(prefix='.pending-',dir=home))
            for name,data in files.items():_write(tmp/name,data)
            _write(tmp/'manifest.json',raw);_flush_dir(tmp)
            if fault:fault('before_generation_rename')
            os.rename(tmp,folder);_flush_dir(home)
        require(read_generation(home,pointer,check)==payload,ERROR)
        if fault:fault('before_pointer_commit')
        require(assemble(root,task)==payload and _read_pointer(home,check)==prior,ERROR);check()
        with tempfile.NamedTemporaryFile(dir=home,prefix='.pointer-',delete=False) as f:
            temporary=Path(f.name);f.write((canonical(pointer)+'\n').encode('utf8'));f.flush();os.fsync(f.fileno())
        try:
            check();os.replace(temporary,home/'current.json');_flush_dir(home);check()
        finally:temporary.unlink(missing_ok=True)
        if fault:fault('after_pointer_commit')
        check()
        return {'status':'PUBLISHED','generation':generation,'transfer':payload['transfer'],'artifacts':{n:(home/generation/n).relative_to(root).as_posix() for n in RENDERED},'release_authorized':False}


def status(root,task):
    public=_public_stamp(root);check=lambda:_guard(root,public)
    home,scope,_=_position(root,task)
    try:
        check();require(scope==public[1],ERROR)
        p=_read_pointer(home,check)
        if p is None:
            check();return {'status':'NO_CURRENT_SCOPE_BUNDLE','next_tool':'task_resume','release_authorized':False}
        body=read_generation(home,p,check)
        current=assemble(root,task)
        cutoff=current.get('checkpoint_cutoff',{})
        if cutoff.get('status') in ('STALE','UNAVAILABLE'):
            check()
            return {'status':'HISTORIC_OR_STALE','historic_generation':p['generation'],
                    'reasons':['checkpoint_cutoff_changed',*cutoff.get('reasons',[])],
                    'next_tool':'checkpoint-task','release_authorized':False}
        if body!=current:
            check()
            before=body.get('basis',{});after=current.get('basis',{})
            reasons=[k for k in ('git','graph_sha256','receipt_sha256','visible_inputs_sha256','metadata_sha256','map_verified') if before.get(k)!=after.get(k)]
            if not reasons:reasons=['task_records_or_projections_changed']
            return {'status':'HISTORIC_OR_STALE','historic_generation':p['generation'],'reasons':reasons,'next_tool':'task_resume','release_authorized':False}
        require(_read_pointer(home,check)==p,ERROR);check()
        return {'status':'CURRENT_GENERATION' if body['basis']['map_verified'] else 'UNVERIFIED_GENERATION','generation':p['generation'],
                'handoff':body,'artifacts':{n:(home/p['generation']/n).relative_to(root).as_posix() for n in RENDERED},'release_authorized':False}
    except (ValueError,OSError,TypeError,KeyError,AttributeError,RuntimeError,UnicodeError):
        return {'status':'UNAVAILABLE_OR_STALE','next_tool':'task_resume','release_authorized':False}


def recover(root,task):
    """Repair the pointer only to a fully validated exact CURRENT generation.

    An old generation whose basis changed remains historical on disk; cannot
    silently restore it as current or select another scope.
    """
    from .following import exclusive
    public=_public_stamp(root);check=lambda:_guard(root,public)
    home,scope,_=_position(root,task);check();require(scope==public[1] and home.is_dir(),ERROR)
    with exclusive(root,lock_path=(home/'writer.lock').relative_to(root).as_posix()):
        old_pointer=_checked(check,digest_or_none,local(root,(home/'current.json').relative_to(root).as_posix()))
        payload=assemble(root,task);require(payload.get('checkpoint_cutoff',{}).get('status') not in ('STALE','UNAVAILABLE'),
                  'Checkpoint cutoff changed; save a new explicit checkpoint')
        require(payload['basis']['map_verified'] and payload['basis']['authority']==(scope.digest if scope else None),ERROR)
        generation,files=render(payload);manifest=_manifest(generation,files)
        raw=(canonical(manifest)+'\n').encode('utf8');pointer_body=dict(schema=1,generation=generation,manifest_sha256=bytehash(raw));pointer=dict(pointer_body,checksum=worklog.digest(pointer_body))
        require(read_generation(home,pointer,check)==payload and assemble(root,task)==payload and _checked(check,digest_or_none,local(root,(home/'current.json').relative_to(root).as_posix()))==old_pointer,ERROR);check()
        with tempfile.NamedTemporaryFile(dir=home,prefix='.recover-',delete=False) as f:
            temporary=Path(f.name);f.write((canonical(pointer)+'\n').encode('utf8'));f.flush();os.fsync(f.fileno())
        try:
            check();os.replace(temporary,home/'current.json');_flush_dir(home);check()
        finally:temporary.unlink(missing_ok=True)
        return {'status':'RECOVERED_CURRENT','generation':generation,'release_authorized':False}
