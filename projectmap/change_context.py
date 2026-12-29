"""Recompute reminders from actual inputs, independently of the client's conversation."""
from collections import Counter

from . import memory
from .config import load_config
from .context import tracked_files
from .knowledge import collect
from .release import require


def edits(changes):
    # Configuration, unverified hashes and generated map refreshes are not source edits.
    return {p for k in ('added','modified','removed') for p in (changes or {}).get(k,[])}


def documented(root,paths):
    cfg=load_config(root)
    if getattr(cfg,'knowledge',{}).get('enabled',True) is False:
        return
    notes=collect(root,cfg,tracked_files(root,config=cfg),reference_paths=paths)['notes']
    for n in notes:
        # Only an explicit repository-relative path, never a basename or token similarity.
        text=n['title']+' '+n.get('excerpt','')
        yield dict(kind=n['type'],id=n['source']+'#'+str(n['line']),source=n['source'],
                   line=n['line'],summary=text.strip()[:360],matched=sorted(n['references']),
                   reference_lines=n['references'],status='documented',origin='document',enforced=False,checks=[])


def reminders(root,paths,direct):
    # Empty paths in the general search API mean "all". Here they mean "no edits".
    if not paths:return
    accepted=memory.view(root,dict(paths=sorted(paths)),related=True)
    for s in accepted:
        yield dict(id=s['id'],kind=s['kind'],origin='memory',source=s['source'],
                   matched=s['matched'],status=s['status'],summary=s['summary'][:360],
                   reason=s['decision_reason'][:260],owner=s['decided_by'],checks=s['checks'],
                   source_current=s['source_current'],gaps=s['gaps'],enforced=s['kind']=='rule' and 'memory/'+s['id'] in direct['rules'])
    attached={'memory/'+s['id'] for s in accepted if s['kind']=='rule'}
    for group in ('incidents','rules'):
        for key,r in direct[group].items():
            if group=='rules' and key in attached:continue
            item=dict(id=key,kind=group[:-1],origin='workflow',source=r['source'],
                      matched=r['matched'],status=r['status'],checks=r.get('checks',[]),
                      enforced=r.get('level')=='required')
            if group=='incidents':
                item.update(summary=r['summary'][:360],regression=r['regression'][:260])
                if r.get('cause'):item['cause']=r['cause'][:260]
                if r.get('fix'):item['fix']=r['fix'][:260]
            else:
                item.update(summary=r['text'][:360],reason=r['why'][:260],owner=r['owner'])
            yield item
    yield from documented(root,paths)


def build(root,profile,changes,*,basis,planned=None,required=None,statuses=None,offset=0,limit=10):
    from .workflow import match
    require(type(offset)==int and type(limit)==int and offset>=0 and 1<=limit<=100,'Проверьте границы страницы')
    paths=edits(changes)
    outside=paths-set(planned) if planned is not None else set()
    direct=match(profile,paths) if paths else {'rules':{},'incidents':{}}
    obligations=dict(required or {})
    for rule in direct['rules'].values():
        if rule['level']=='required':
            for key in rule['checks']:
                obligations['rule/'+key]=profile['checks'][key]['kind']
    rows=list(reminders(root,paths,direct))
    linked={key for r in rows for key in r['checks']}
    checks=[]
    for key in sorted(set(obligations)|{'rule/'+k for k in linked}):
        info=profile.get('checks',{}).get(key[5:],{}) if key.startswith('rule/') else {}
        checks.append(dict(id=key,kind=obligations.get(key,info.get('kind')),title=info.get('title',key)[:220],
                           required=key in obligations,linked=key.startswith('rule/') and key[5:] in linked,
                           status=(statuses or {}).get(key,'NOT RUN') if key in obligations else 'ADVISORY'))
    checks.sort(key=lambda c:(not c['required'],c['status']=='PASS',not c['linked']))
    for r in rows:
        r['outside_plan']=bool(outside.intersection(r['matched'])) if planned is not None else None
        r['matched_count']=len(r['matched'])
        r['matched']=sorted(r['matched'],key=lambda p:p not in outside)[:5]
        if 'reference_lines' in r:
            r['reference_lines']={p:r['reference_lines'][p] for p in r['matched']}
        r['checks']=['rule/'+k for k in r['checks']]
    rows.sort(key=lambda r:(not r['outside_plan'],r['origin']=='document',not r['enforced'],
                            r['kind']!='incident',r['id']))
    def page(items):
        return dict(total=len(items),items=items[offset:offset+limit],offset=offset,
                    next_offset=offset+limit if offset+limit<len(items) else None)
    return dict(basis=basis,available=changes is not None,
                edits=page(sorted(paths,key=lambda p:(p not in outside,p))),
                outside_plan=page(sorted(outside)) if planned is not None else None,
                reminders=page(rows),by_kind=dict(Counter(r['kind'] for r in rows)),
                checks=page(checks),pending=sum(c['required'] and c['status']!='PASS' for c in checks),
                tests_executed=False,next_tool='change_context',
                note='Связи по путям. Документы и инциденты требуют сверки. PASS относится к журналу текущего ревью.')
