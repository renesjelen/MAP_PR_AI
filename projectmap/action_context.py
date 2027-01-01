"""One exact, bounded next-action packet over a visible, checked graph.
Candidate selection remains separate from static source evidence. No execution.
"""
from __future__ import annotations
import json
import re
from .budget import counter
from .brief import wire, stamp
from .task_tools import resolve, _key, _checked, get_symbol_source, CALLS


def action_packet(g,args):
    count=counter(g.root);budget=min(8192,max(64,int(args.get('max_tokens',768))))
    query=args['query'];n=resolve(g,query)
    prior=args.get('since','')
    if prior and (not args.get('session') or args.get('source_since')):raise ValueError('Action continuation requires the same session, without source_since')
    if n['kind']!='symbol':raise ValueError('Action view requires an exact symbol')
    path=n['path'];_checked(g,path)
    entry={'key':_key(n),'path':path,'line':n['line'],'span':[n['line'],n.get('end_line') or n['line']]}
    entry['file_text_sha256']=g.nodes['file:'+path]['text_sha256']
    source_args={'query':_key(n),'max_tokens':min(768,max(384,budget//3))}
    if args.get('focus'):source_args.update(focus=args['focus'],radius=2)
    if args.get('session'):source_args['session']=args['session']
    if args.get('source_since'):source_args['since']=args['source_since']
    if 'profile' in args:source_args['profile']=args['profile']
    source=json.loads(get_symbol_source(g,source_args));
    groups={'dependencies':[],'consumers':[],'tests':[],'decisions':[]}
    checked={path}; stale=0;seen=set()
    for incoming, edges in ((False,g.out.get(n['id'],())),(True,g.inc.get(n['id'],()))):
        for e in edges:
            if e['rel'] not in CALLS|{'covers'}:continue
            peer=g.nodes.get(e['from'] if incoming else e['to'])
            if not peer or peer['kind'] not in ('symbol','file') or peer['id']==n['id']:continue
            peer_path=peer['path']; ident=(incoming,peer['id'],e['rel'])
            if ident in seen:continue
            seen.add(ident)
            if peer_path not in checked:
                try:_checked(g,peer_path)
                except (ValueError,OSError,KeyError,TypeError):stale+=1;continue
                checked.add(peer_path)
            relation=e['rel'];basis=e.get('how'); name='tests' if relation=='covers' else ('consumers' if incoming else 'dependencies')
            groups[name].append({'key':_key(peer),'line':peer.get('line'),'site':{'path':peer_path if incoming else path,'line':e.get('line')},'relation':relation,'basis':basis,'confidence':'advisory' if relation!='calls' or basis in ('unique','url_only',None) else 'static'})
    # Never infer a decision from matching words. An explicit task can be
    # consulted through the existing guarded resume tool; scoped views do not
    # grant access to another task or its text by implication.
    gaps=[]
    if args.get('task') and not hasattr(g,'profile_paths'):
        from .scope import authority
        if authority(g.root) is None:
            from .workflow import dispatch
            try:
                raw=dispatch('task_resume',g,{'task':args['task'],'max_tokens':768})
                values=json.loads(raw) if isinstance(raw,str) else raw
                for item in values.get('sections',{}).get('decisions',[]):
                    if path not in item.get('matched',[]) or item.get('source_current') is not True:continue
                    note=item.get('source');node=g.nodes.get('file:'+note) if isinstance(note,str) else None
                    if node is None:continue
                    try:
                        from .freshness import local, sha
                        from .task_tools import _text
                        if _text(g,note) is None or not node.get("content_sha256") or sha(local(g.root,note))!=node["content_sha256"]:
                            continue
                    except (ValueError,OSError,KeyError,TypeError):continue
                    groups['decisions'].append({k:item[k] for k in ('id','source','summary','status','source_current') if k in item})
            except (ValueError,OSError,KeyError,TypeError):gaps.append('Task decision context unavailable; use task_resume.')
    if not groups['decisions']:gaps.append('No current path-bound decision in this packet; consult task_resume if a task is known.')
    if not groups['tests']:gaps.append('No static test edge found; this is not evidence that no test exists.')
    if stale:gaps.append(f'{stale} adjacent anchors not current; omitted without source details.')
    focus=args.get('focus','').casefold()
    selector=focus.rsplit('.',1)[-1]
    for name in groups:
        groups[name].sort(key=lambda row:(bool(selector) and selector not in str(row.get('key','')).casefold(),row.get('confidence')!='static',row.get('key',''),row.get('line') or 0))
    packet={'view':'action','entry':entry,'static_only':True,'tests_executed':False,'sections':{},'omitted':{},'gaps':gaps}
    # Receipt identifies retained visible groups, never authorizes or replaces
    # the fresh source/authority check. A new session or narrower profile gets
    # a full view; no old path or group contents are echoed.
    from .scope import authority, stamp as scope_stamp
    auth=authority(g.root)
    scope=stamp([str(g.root.resolve()),args.get('profile'),sorted(getattr(g,'profile_paths',())) if hasattr(g,'profile_paths') else None,
                 scope_stamp(auth),args.get('session'),entry['key'],args.get('focus',''),budget,args.get('task')])
    groups_order=('source','dependencies','consumers','tests','decisions')
    def receipt_for(value):
        meta={k:v for k,v in value.items() if k not in ('sections','receipt')}
        return 'a2.'+scope+'.'+stamp(meta)+''.join('.'+chr(65+groups_order.index(k))+stamp(v) for k,v in value['sections'].items())
    def full():
        return dict(packet,receipt=receipt_for(packet)) if args.get('session') else packet
    def sized():return count(wire(full()))<=budget
    if not sized():
        reply=wire({'view':'details_required','reason':'budget','next_tool':'get_symbol_source','runtime_verified':False})
        return reply if count(reply)<=budget else '…'
    # Stable identity and source first, then one whole row from each group;
    # keep omitted counts including source if it cannot fit.
    packet['omitted']={k:len(v) for k,v in groups.items() if v}
    packet['omitted']['source']=1
    if not sized():
        packet['gaps']=['Budget too small for detailed action packet.']
    packet['sections']['source']=source;packet['omitted'].pop('source')
    if not sized():packet['sections'].pop('source');packet['omitted']['source']=1
    for i in range(max(map(len,groups.values()),default=0)):
        for name,rows in groups.items():
            if i>=len(rows) or i!=len(packet['sections'].get(name,[])):continue
            kept=packet['sections'].setdefault(name,[]);kept.append(rows[i]); remaining=len(rows)-len(kept)
            if remaining:packet['omitted'][name]=remaining
            else:packet['omitted'].pop(name,None)
            if not sized():
                kept.pop();packet['omitted'][name]=remaining+1
                if not kept:packet['sections'].pop(name)
    if not sized():
        reply=wire({'view':'details_required','reason':'budget','next_tool':'get_symbol_source','runtime_verified':False})
        return reply if count(reply)<=budget else '…'
    if not packet['sections']:
        packet['view']='details_required'
        packet['next_tool']='get_symbol_source'
        if not sized():
            packet={'view':'details_required','reason':'budget','next_tool':'get_symbol_source','runtime_verified':False}
    _checked(g,path)
    if not sized():return '…'
    answer=full()
    if packet.get('view')=='action' and prior and re.fullmatch(r'a2\.[0-9a-f]{20}\.[0-9a-f]{20}(?:\.[A-E][0-9a-f]{20})*',prior) and prior.startswith('a2.'+scope+'.'):
        if prior==answer['receipt']:
            unchanged={'view':'unchanged','entry':entry,'static_only':True,'tests_executed':False,'reuse_receipt':True}
            if count(wire(unchanged))<=budget:return wire(unchanged)
        else:
            known={x[0]:x[1:] for x in prior.split('.')[3:]}
            delta=dict(answer,view='delta',sections={k:v for k,v in answer['sections'].items() if known.get(chr(65+groups_order.index(k)))!=stamp(v)},
                       removed=[k for i,k in enumerate(groups_order) if chr(65+i) in known and k not in answer['sections']])
            if count(wire(delta))<=budget:return wire(delta)
    return wire(answer)