"""Compare supplied external observations to a just-verified local call report.

No external process or source lookup. An external match never promotes a claim.
"""
import re


def compare(report, observations):
    def need(ok):
        if not ok:
            raise ValueError('Invalid semantic observation; use one record per provider and site')
    need(isinstance(observations,list) and 1 <= len(observations) <= 64)
    by_site = {(c['selector']['path'],c['selector']['line'],c['selector']['spelling']):c
               for c in report['claims']}
    seen=set()
    results=[]
    for row in observations:
        need(isinstance(row,dict) and set(row)=={'provider','path','line','spelling','input_digest','targets'})
        provider=row['provider']
        need(provider in ('serena','lsp','griffe','scip'))
        need(type(row['line']) is int and isinstance(row['path'],str) and isinstance(row['spelling'],str))
        key=(row['path'],row['line'],row['spelling'])
        need(key in by_site and (provider,key) not in seen)
        seen.add((provider,key))
        claim=by_site[key]
        targets=row['targets']
        need(isinstance(targets,list) and len(targets)<=32)
        need(isinstance(row['input_digest'],str) and re.fullmatch('[a-f0-9]{64}',row['input_digest']))
        for t in targets:
            need(isinstance(t,dict) and set(t)=={'path','line','file_text_digest'}
                 and isinstance(t['path'],str) and type(t['line']) is int and t['line']>0
                 and isinstance(t['file_text_digest'],str) and re.fullmatch('[a-f0-9]{64}',t['file_text_digest']))
        if row['input_digest']!=claim['input_digest']:
            status='STALE_INPUT'
        elif claim['status']!='verified':
            status='LOCAL_UNRESOLVED'
        elif not targets:
            status='NO_EXTERNAL_TARGET'
        elif len(targets)>1:
            status='AMBIGUOUS'
        else:
            dest=claim['transitions'][-1]
            t=targets[0]
            if t['path']!=dest['path']:
                status='DIFFERENT_TARGET'
            elif t['file_text_digest']!=dest['file_text_digest']:
                status='STALE_TARGET'
            elif t['line']!=dest['lines'][0]:
                status='DIFFERENT_LINE'
            else:
                status='MATCH'
        results.append(dict(provider=provider,claim_id=claim['claim_id'],status=status))
    return dict(observations=results,uncompared=[c['claim_id'] for key,c in by_site.items()
                if not any(site==key for _,site in seen)],trust='external_declaration_only',
                proves_execution=False,scope='definition_only')
