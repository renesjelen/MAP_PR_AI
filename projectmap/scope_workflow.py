"""Active-authority structured workflow. Legacy/free prose is never projected.

Private append-only event chain is scoped to profile, exact allowed path set,
contract and config. Every event retains exact manifest/graph/receipt/source
hashes. Re-pin of the same path set and contract may reverify a saved reviewed
snapshot, never an old result from a narrower/different authority.
"""
from __future__ import annotations

import json
from datetime import datetime,timezone
from pathlib import Path

from .config import load_config_public
from .freshness import local,sha,metadata,RECEIPT,verify_public
from .release import read_model,read_json,require,valid_sha
from .scope import authority,assert_profile,config as scoped_config
from .scope_records import workflow_claims
from .worklog import digest,identifier,scope_decisions_valid
from .following import exclusive
from .paths import is_test_path

STORE='.projectmap/private-sessions/scoped-workflow'
MAX_EVENTS=500
MAX_BYTES=2_000_000
ERROR='Scoped workflow evidence unavailable or stale; prepare in the current active scope'
KINDS={'plan','review','handoff'}
WARNING_CODES={'unsealed_baseline','outside_profile','unknown_hash','depth_limit','parse_errors','missing_tests',
               'no_test_witness','no_declared_journeys','inferred_links','removed_files','new_files','behavior_changed','behavior_unavailable'}


def basis(g):
    from .scope import _public_stamp
    public=_public_stamp(g.root)
    cfg=load_config_public(g.root);scope=authority(g.root,cfg)
    require(scope is not None and public[1]==scope and _public_stamp(g.root)==public,ERROR)
    g.reload();stamp=g.scope_stamp()
    model=read_model(g.root,g.data);profile=model['profiles'][scope.name]
    contract={k:v for k,v in profile.items() if k not in {'version','pins'}}
    config_sha=metadata(g.root).get('.projectmap/config.yaml')
    realm=digest([scope.name,sorted(scope.pins),contract,config_sha])
    current={}
    for path in scope.pins:
        require(_public_stamp(g.root)==public,ERROR)
        f=local(g.root,path)
        require(_public_stamp(g.root)==public,ERROR)
        current[path]=sha(f) if f.is_file() else None
        require(_public_stamp(g.root)==public,ERROR)
    proof=dict(authority=scope.digest,realm=realm,config_sha256=config_sha,graph_sha256=sha(g.path),
               receipt_sha256=sha(local(g.root,RECEIPT)),snapshot=current)
    require(_public_stamp(g.root)==public and g.scope_stamp()==stamp and _public_stamp(g.root)==public,ERROR)
    return cfg,scope,profile,proof,stamp


def paths_checked(paths,scope):
    require(isinstance(paths,list) and all(isinstance(p,str) and p in scope.pins for p in paths),ERROR)
    return sorted(set(paths))


def check_map(profile,scope):
    result={}
    for name,row in profile.get('checks',{}).items():
        path=row.get('test');node=row.get('nodeid')
        require(path is None or path in scope.pins,ERROR)
        result['case/'+name]={'id':'case/'+name,'kind':'manual' if row['entrypoint']=='manual' else 'auto',
                            'test_path':path,'nodeid':node}
    for path in scope.pins:
        if is_test_path(path):result['file/'+path]={'id':'file/'+path,'kind':'auto','test_path':path,'nodeid':None}
    return result


def required_checked(ids,profile,scope):
    possible=check_map(profile,scope)
    require(isinstance(ids,list) and all(isinstance(k,str) and k in possible for k in ids),ERROR)
    return sorted(set(ids))


def source_relation(event,current,scope):
    if event['basis']['snapshot']!=current['snapshot']:return 'HISTORIC'
    if event['basis']['authority']==scope.digest:return 'CURRENT_PINNED' if current['snapshot']==scope.pins else 'WORKING_UNVERIFIED'
    # Namespace includes exact path set/contract/config. Only an exact reviewed
    # snapshot matching the newly verified active pins may be revalidated.
    return 'REVERIFIED_CURRENT' if current['snapshot']==scope.pins else 'HISTORIC'


def task_dir(root,where,task):return local(root,STORE+'/'+where['realm']+'/'+identifier(task))


def inspect_payload(payload,scope,profile):
    # Never return arbitrary recursively nested JSON from local records. The
    # stored structured shape is checked against the current active authority.
    require(isinstance(payload,dict) and set(payload)=={'requested','impacted','required','changes','outside_plan','accepted_paths','warnings','plan_digest','witnesses','witnesses_truncated'},ERROR)
    for key in ('requested','impacted','changes','outside_plan','accepted_paths'):
        require(paths_checked(payload[key],scope)==payload[key],ERROR)
    require(required_checked(payload['required'],profile,scope)==payload['required'],ERROR)
    require(isinstance(payload['warnings'],list) and all(w in WARNING_CODES for w in payload['warnings']),ERROR)
    require(payload['plan_digest'] is None or valid_sha(payload['plan_digest']),ERROR)
    require(set(payload['accepted_paths'])<=set(payload['outside_plan']),ERROR)
    from .regression import LINKS
    require(isinstance(payload['witnesses'],list) and len(payload['witnesses'])<=500 and type(payload['witnesses_truncated']) is bool,ERROR)
    for link in payload['witnesses']:
        require(isinstance(link,dict) and set(link)=={'snapshot','path','via','relation','line','distance','inferred','source_sha256'} and
                link['snapshot'] in ('baseline','working') and link['path'] in scope.pins and link['via'] in scope.pins and
                link['relation'] in LINKS and (link['line'] is None or type(link['line']) is int and link['line']>=0) and
                type(link['distance']) is int and link['distance']>0 and type(link['inferred']) is bool and valid_sha(link['source_sha256']),ERROR)
    return payload


def events(root,where,task,scope,profile):
    home=task_dir(root,where,task)
    if not home.is_dir():return []
    records=[];prev=None
    names=sorted(home.glob('*.json'))
    require(len(names)<=MAX_EVENTS,ERROR)
    for i,path in enumerate(names,1):
        require(local(root,path.relative_to(root).as_posix())==path and path.is_file() and path.stat().st_size<=MAX_BYTES,ERROR)
        value=read_json(path)
        require(isinstance(value,dict) and set(value)=={'schema','task','kind','seq','previous','basis','payload','private_draft','checksum'} and
                value['schema']==1 and value['task']==task and value['kind'] in KINDS and value['seq']==i and value['previous']==prev,ERROR)
        checksum=value['checksum'];body={k:v for k,v in value.items() if k!='checksum'}
        require(valid_sha(checksum) and digest(body)==checksum and path.name==f'{i:05d}-{checksum}.json',ERROR)
        old=value['basis'];require(isinstance(old,dict) and set(old)=={'authority','realm','config_sha256','graph_sha256','receipt_sha256','snapshot'} and
                     old['realm']==where['realm'] and old['config_sha256']==where['config_sha256'] and
                     all(valid_sha(old[k]) for k in ('authority','realm','graph_sha256','receipt_sha256')) and
                     isinstance(old['snapshot'],dict) and set(old['snapshot'])==set(scope.pins) and
                     all(h is None or valid_sha(h) for h in old['snapshot'].values()),ERROR)
        inspect_payload(value['payload'],scope,profile)
        # Private prose is retained but never read back into a public payload.
        require(isinstance(value['private_draft'],dict),ERROR)
        records.append(value);prev=checksum
    return records


def latest(rows,kind):return next((r for r in reversed(rows) if r['kind']==kind),None)


def available_tasks(root,where,scope,profile):
    directory=local(root,STORE+'/'+where['realm'])
    if not directory.is_dir():return []
    result=[]
    for child in sorted(directory.iterdir()):
        if not child.is_dir() or child.resolve()!=child:continue
        try:task=identifier(child.name)
        except ValueError:continue
        rows=events(root,where,task,scope,profile)
        if rows:result.append(task)
        require(len(result)<=100,ERROR)
    return result


def append(root,where,task,kind,payload,private,rows):
    require(kind in KINDS and len(rows)<MAX_EVENTS,ERROR)
    seq=len(rows)+1;body=dict(schema=1,task=task,kind=kind,seq=seq,previous=rows[-1]['checksum'] if rows else None,
                              basis=where,payload=payload,private_draft=private)
    checksum=digest(body);text=json.dumps(dict(body,checksum=checksum),ensure_ascii=False,sort_keys=True,indent=2)+'\n'
    require(len(text.encode('utf8'))<=MAX_BYTES,ERROR)
    home=task_dir(root,where,task);home.mkdir(parents=True,exist_ok=True)
    file=local(root,home.relative_to(root).as_posix()+f'/{seq:05d}-{checksum}.json')
    # Durable staging then atomic exclusive publication. A crash before link
    # leaves an ignored private temp, never a partial .json event.
    import os,tempfile
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',newline='',dir=home,delete=False) as stream:
        temporary=Path(stream.name);stream.write(text);stream.flush();os.fsync(stream.fileno())
    try:
        os.link(temporary,file)
        require(file.read_text('utf8')==text,ERROR)
    finally:temporary.unlink(missing_ok=True)
    return checksum


def plan_data(g,args,scope,profile,claims,where,rows,kind):
    from .regression import regression_plan
    requested=paths_checked(args.get('paths',[]),scope)
    prior=latest(rows,'plan');review=latest(rows,'review')
    if kind=='review':
        require(prior is not None,ERROR)
        requested=sorted(set(requested)|set(prior['payload']['requested']))
    queries=list(dict.fromkeys(requested+args.get('queries',[])))
    require(len(queries)<=32,ERROR)
    report=json.loads(regression_plan(g,dict(profile=scope.name,queries=queries) if queries else {'profile':scope.name}))
    require(report['sealed_baseline'] and not report['outside_profile'],ERROR)
    requested=paths_checked(sorted(set(requested)|set(report['planned'].values())),scope)
    impacted=paths_checked(sorted(set(requested)|set(report['seeds'])|{p for tree in report['impact'].values() for p in tree}),scope)
    require(not set(report['warnings'])-WARNING_CODES,ERROR)
    required={'case/'+k for k,v in report['checks'].items() if v['required']}
    for row in claims:
        if row['required'] and set(row['paths'])&set(impacted):required.update('case/'+k for k in row['checks'])
    bycheck=check_map(profile,scope)
    named={bycheck[k]['test_path'] for k in required}
    required.update('file/'+p for p,v in report['tests'].items() if v['required'] and p not in named)
    if prior and kind=='review':required.update(prior['payload']['required'])
    if review and kind=='review':required.update(review['payload']['required'])
    # Working source changes can precede repinning and map refresh; retain
    # original task scope and compare exact initial snapshot, not just latest graph.
    previous=prior['basis']['snapshot'] if prior and kind=='review' else scope.pins
    changes=paths_checked(sorted(p for p,h in where['snapshot'].items() if h!=previous.get(p)),scope)
    outside=sorted(set(changes)-set(prior['payload']['requested'])) if prior and kind=='review' else []
    decisions=args.get('scope_decisions')
    require(decisions is None or scope_decisions_valid(outside,decisions),ERROR)
    accepted=outside if decisions is not None and scope_decisions_valid(outside,decisions) else []
    witnesses=[]
    for snapshot,tree in sorted(report['impact'].items()):
        for path,link in sorted(tree.items()):
            if not link.get('distance'):continue
            h=(scope.pins if snapshot=='baseline' else where['snapshot']).get(path)
            require(valid_sha(h),ERROR)
            witnesses.append(dict(snapshot=snapshot,path=path,via=link['via'],relation=link['relation'],line=link.get('line'),
                                  distance=link['distance'],inferred=link['inferred'],source_sha256=h))
    return inspect_payload(dict(requested=requested,impacted=impacted,required=required_checked(sorted(required),profile,scope),
                               changes=changes,outside_plan=outside,accepted_paths=accepted,warnings=sorted(report['warnings']),
                               plan_digest=prior['checksum'] if prior and kind=='review' else None,
                               witnesses=witnesses[:500],witnesses_truncated=len(witnesses)>500),scope,profile)


def observed_checks(g,ids,profile,scope):
    from .coverage_ledger import project
    evidence=project(g)['test_results'];out=[]
    mapped=check_map(profile,scope)
    for key in ids:
        row=dict(mapped[key],status='UNKNOWN',proof=[])
        # A file, a manual test or unbound command is not an exact case. A
        # matching current normalized runtime node can prove only that outcome.
        node=row['nodeid']
        hits=[r for r in evidence if node and r['nodeid']==node and r['source_relation']=='CURRENT']
        statuses={r['current_outcome'] for r in hits}
        if len(statuses)==1:row['status']=next(iter(statuses))
        elif len(statuses)>1:row['status']='CONFLICT'
        row['proof']=[{k:r[k] for k in ('nodeid','run_id','artifact_sha256','source_relation','current_outcome')} for r in hits]
        row['business_rule_verified']=False
        out.append(row)
    return out


def continuation(g,scope,profile,where,rows):
    plan=latest(rows,'plan');review=latest(rows,'review');handoff=latest(rows,'handoff')
    state=dict(stage='prepare',next_tool='task_prepare',scope_limited=True,accepted=False,tests_executed=False)
    if not plan:return state
    requested=plan['payload']['requested'];required=set(plan['payload']['required'])
    if review:required.update(review['payload']['required'])
    pr=source_relation(plan,where,scope)
    state.update(plan=dict(record_id=plan['checksum'],requested=requested,required=sorted(required),source_relation=pr),stage='review',next_tool='change_review')
    if pr!='HISTORIC':
        state['plan']['proof']=dict(graph_sha256=plan['basis']['graph_sha256'],receipt_sha256=plan['basis']['receipt_sha256'],
                                  witnesses=plan['payload']['witnesses'],witnesses_truncated=plan['payload']['witnesses_truncated'])
    if review:
        rr=source_relation(review,where,scope)
        data=review['payload'];same=rr in ('CURRENT_PINNED','REVERIFIED_CURRENT') and data['plan_digest']==plan['checksum']
        status='recorded' if set(data['accepted_paths'])==set(data['outside_plan']) else 'required'
        state['review']=dict(record_id=review['checksum'],source_relation=rr,changes=data['changes'],outside_plan=data['outside_plan'],
                        scope_review=status,required=sorted(required))
        if rr!='HISTORIC':
            state['review']['proof']=dict(graph_sha256=review['basis']['graph_sha256'],receipt_sha256=review['basis']['receipt_sha256'],
                                      witnesses=data['witnesses'],witnesses_truncated=data['witnesses_truncated'])
        state['stage']='verify' if same and status=='recorded' else 'review'
        state['next_tool']='task_complete' if state['stage']=='verify' else 'change_review'
    if handoff:
        hr=source_relation(handoff,where,scope)
        if hr!='HISTORIC':
            state['handoff']=dict(record_id=handoff['checksum'],source_relation=hr,paths=handoff['payload']['requested'],
                                  next_tool=state['next_tool'],unreviewed_prose_withheld=bool(handoff['private_draft']))
    state['checks']=observed_checks(g,sorted(required),profile,scope)
    return state


def completion(g,scope,profile,where,rows):
    state=continuation(g,scope,profile,where,rows);checks=state.get('checks',[])
    blockers=[]
    if not verify_public(g.root).get('ok'):blockers.append('map_not_verified')
    if 'plan' not in state:blockers.append('missing_plan')
    if 'review' not in state:blockers.append('missing_review')
    elif state['review']['source_relation'] not in ('CURRENT_PINNED','REVERIFIED_CURRENT'):blockers.append('different_sources')
    elif state['review']['scope_review']!='recorded':blockers.append('scope_review_required')
    if state.get('stage')=='review' and 'review' in state and not blockers:blockers.append('different_plan')
    if not checks:blockers.append('no_required_checks_declared')
    blockers.extend('check_not_proven:'+r['id'] for r in checks if r['status']!='PASS')
    return dict(state,blockers=blockers,ready_for_review=not blockers,accepted=False,business_rule_verified=False,
                release_authorized=False)


def current_views(g,scope,profile,claims):
    from .architecture import overview
    return dict(active_scope=scope.name,scope_limited=True,dependencies='unknown_outside_active_scope',
        scope_authority=scope.digest,goals=[r for r in claims if r['kind']=='goal'],
        constraints=[r for r in claims if r['kind']=='constraint'],decisions=[r for r in claims if r['kind']=='decision'],
        architecture=overview(g.data.get('architecture'),'active_index'),legacy_history='withheld_without_current_scope_proof',
        claim_scope='exact_active_pinned_source_only',uncertainty='missing_proven_claims_are_unknown_not_absent')


def bounded(root,name,args,result):
    # Exact current scope paging only; never consume an old arbitrary receipt.
    if args.get('since') is not None:raise ValueError('Scoped compact receipt continuation is not yet available')
    if 'offset' in args or 'limit' in args:
        offset=args.get('offset',0);limit=args.get('limit',25)
        require(type(offset) is int and offset>=0 and type(limit) is int and 1<=limit<=100,ERROR)
        # Page only active structured items. Required check IDs elsewhere in
        # continuation remain intact; page metadata explicitly counts omissions.
        for field in ('checks','goals','constraints','decisions'):
            if isinstance(result.get(field),list):
                rows=result[field];result[field]=rows[offset:offset+limit]
                result.setdefault('pages',{})[field]=dict(total=len(rows),offset=offset,next_offset=offset+limit if offset+limit<len(rows) else None)
    budget=args.get('max_tokens')
    if budget is not None:
        from .budget import counter
        count=counter(root)
        if count(json.dumps(result,ensure_ascii=False))>budget:
            summary=dict(scope_limited=True,compact=True,detail_available=name,next_tool=result.get('next_tool',name),
                         stage=result.get('stage'),accepted=False,detail_omitted=True)
            if count(json.dumps(summary,ensure_ascii=False))>budget:raise ValueError('Request scoped details separately')
            return summary
    return result


def dispatch(name,g,args,*,save=False):
    cfg,scope,profile,where,initial=basis(g);assert_profile(scope,args.get('profile'))
    require(not args.get('since') and not args.get('as_of'),ERROR)
    require('note_refs' not in args,ERROR) # scoped prose/refs require Stage2 source declarations
    task=args.get('task')
    if task is not None:identifier(task)
    require(not save or (task and name in {'task_prepare','change_review','agent_handoff'}),ERROR)
    claims=workflow_claims(g.root,g.data,scoped_config(g.root,cfg))
    # A working edit in an explicitly pinned workflow source prevents proof
    # projection until that source is repinned; ordinary code changes are
    # reviewed as working/unverified and never used as current runtime evidence.
    def run():
        selected_task=task;options=[]
        if not selected_task and not save and name in {'agent_start','task_resume','change_context','agent_handoff'}:
            options=available_tasks(g.root,where,scope,profile)
            if len(options)==1:selected_task=options[0]
        rows=events(g.root,where,selected_task,scope,profile) if selected_task else []
        saved=None
        if name in ('agent_start','project_overview','project_memory','applicable_rules'):
            selected=paths_checked(args.get('paths',[]),scope)
            if args.get('queries'):
                from .task_tools import resolve
                selected=paths_checked(selected+[resolve(g,q)['path'] for q in args['queries']],scope)
            view_claims=[r for r in claims if (not selected or set(selected)&set(r['paths'])) and
                         (not args.get('subject') or r['id']==args['subject'])]
            if name=='project_memory':view_claims=[r for r in view_claims if r['kind']=='decision']
            result=current_views(g,scope,profile,view_claims)
            if name=='agent_start':result.update(continuation=continuation(g,scope,profile,where,rows),health=verify_public(g.root),next_tool='task_resume' if rows else 'task_prepare',handoff_bundle={'command':'handoff-bundle --task <task-id>','publish_flag':'--publish','automatic_execution':False})
        elif name=='project_environment':
            from collections import Counter
            result=dict(files=len(scope.pins),languages=dict(Counter(n.get('sub') for n in g.nodes.values() if n['kind']=='file')),scope_limited=True)
        elif name=='project_commands':
            result=dict(commands=[r for r in g.data.get('behavior',{}).get('entry_modes',[]) if r.get('path') in scope.pins],verified_execution=False,scope_limited=True)
        elif name in ('task_prepare','impact_analysis','change_review'):
            kind='review' if name=='change_review' else 'plan'
            if save and kind=='plan':require(not rows and verify_public(g.root).get('ok'),ERROR)
            data=plan_data(g,args,scope,profile,claims,where,rows,kind)
            result=dict(data,source_relation='CURRENT_PINNED' if where['snapshot']==scope.pins else 'WORKING_UNVERIFIED',
                        scope_limited=True,accepted=False,tests_executed=False,checks=observed_checks(g,data['required'],profile,scope),
                        scope_review='recorded' if data['accepted_paths']==data['outside_plan'] and (save or not data['outside_plan']) else 'required',
                        next_tool='change_review' if kind=='plan' or not save or data['accepted_paths']!=data['outside_plan'] else 'task_complete')
            if save:
                require(basis(g)[3]==where,ERROR)
                saved=append(g.root,where,task,kind,data,{'scope_decisions':args['scope_decisions']} if 'scope_decisions' in args else {},rows)
        elif name in ('task_resume','change_context'):
            result=continuation(g,scope,profile,where,rows)
            if not rows:result.update(history_status='NO_CURRENT_SCOPE_RECORD')
        elif name=='task_complete':result=completion(g,scope,profile,where,rows)
        elif name=='agent_handoff':
            result=continuation(g,scope,profile,where,rows)
            if save:
                p=latest(rows,'plan');r=latest(rows,'review');require(p is not None,ERROR)
                data=(r or p)['payload'];private={k:args[k] for k in ('summary','next') if k in args}
                require(all(isinstance(v,str) and len(v)<=2000 for v in private.values()),ERROR)
                if 'paths' in args:require(set(paths_checked(args['paths'],scope))<=set(data['impacted']),ERROR)
                require(basis(g)[3]==where,ERROR)
                saved=append(g.root,where,task,'handoff',data,private,rows)
                result['handoff']=dict(record_id=saved,paths=data['requested'],next_tool=result['next_tool'],
                                       unreviewed_prose_withheld=bool(private))
        else:raise ValueError('Scoped workflow view not available without proof')
        if saved:result['saved_record']=saved
        if name in ('agent_start','change_review'):
            from .maintenance import report as maintenance_report
            result['maintenance']=maintenance_report(g.root,result.get('health'))
        if len(options)>1:
            result.update(stage='choose_task',next_tool='task_resume',tasks=options)
        result.update(authority=scope.digest,scope_limited=True,commands_executed=False,release_authorized=False,
                      proof_basis=dict(graph_sha256=where['graph_sha256'],receipt_sha256=where['receipt_sha256'],
                                       snapshot_sha256=digest(where['snapshot']),source_relation='CURRENT_PINNED' if where['snapshot']==scope.pins else 'WORKING_UNVERIFIED'))
        if selected_task and (rows or saved):result['task']=selected_task
        require(basis(g)[3]==where and g.scope_stamp()==initial,ERROR)
        return json.dumps(bounded(g.root,name,args,result),ensure_ascii=False,indent=2)
    if save:
        with exclusive(g.root,lock_path=STORE+'/writer.lock'):
            require(basis(g)[3]==where,ERROR)
            return run()
    return run()
