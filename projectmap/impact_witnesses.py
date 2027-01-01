"""Bounded reverse dependency witnesses over the visible static graph.

No execution or test verdict is inferred from reachability. Unlike file-level
impact, a symbol walk does not jump to unrelated definitions in the same file.
"""
from collections import deque
import hashlib

from .brief import wire
from .budget import counter
from .freshness import local, sha
from .graphbuf import read_text
from .paths import is_test_path
from .task_tools import digest, resolve

RELATIONS=frozenset(('calls','calls_ref','covers','imports','inherits','depends_on',
                     'runs','renders','calls_api','handles','handled_by'))
RESOLVED_CALLS=frozenset(('local','import','module','self','class','package'))
MAX_VISITED=10000
MAX_EXAMINED=100000
MAX_SOURCE_BYTES=32*1024*1024


def basis(edge):
    if edge['rel']=='calls' and edge.get('how') in RESOLVED_CALLS:
        return 'resolved_static_call'
    if edge.get('how') in ('unique','url_only','cargo_use'):
        return 'heuristic'
    if edge['rel']=='covers':
        return 'static_test_association'
    return 'static_reference'


def identity(node):
    return node['id'].partition(':')[2]


def test_candidate(node):
    path=node.get('path') or ''
    return node.get('sub')=='test' or is_test_path(path) or path.endswith('_test.go')


def walk(g,target,depth):
    # A file query seeds its own definitions, but reached consumer files never
    # expand to every definition. A symbol query has exactly one starting node.
    seeds={target['id']}
    if target['kind']=='file':
        seeds.update(n['id'] for n in g.nodes.values()
                     if n.get('path')==target['path'] and n['kind']=='symbol')
    ordered=sorted(seeds)
    capped=len(ordered)>MAX_VISITED
    seeds=set(ordered[:MAX_VISITED])
    states={(key,False):None for key in ordered[:MAX_VISITED]}
    todo=deque((key,False,0) for key in ordered[:MAX_VISITED])
    examined=0;depth_boundary=False;edge_limit=False
    while todo:
        key,weak,distance=todo.popleft()
        if distance>=depth:
            # Even boundary inspection consumes the global edge budget. Do not
            # call a complete result when a further traversal was not attempted.
            for e in g.inc.get(key,()):
                if examined>=MAX_EXAMINED:
                    edge_limit=True;break
                examined+=1
                if e['rel'] in RELATIONS and e['from'] in g.nodes and e['from'] not in seeds:
                    if (e['from'],weak or basis(e)!='resolved_static_call') not in states:
                        depth_boundary=True
            if edge_limit:break
            continue
        incoming=g.inc.get(key,())
        if len(incoming)>MAX_EXAMINED-examined:
            edge_limit=True;break
        examined+=len(incoming)
        for edge in sorted(incoming,key=lambda e:(e['from'],e['rel'],e.get('line') or 0,e.get('how') or '')):
            src=edge['from']
            if edge['rel'] not in RELATIONS or src not in g.nodes or src in seeds:continue
            state=(src,weak or basis(edge)!='resolved_static_call')
            if state in states:continue
            if len(states)>=MAX_VISITED:
                capped=True;break
            states[state]=((key,weak),edge)
            todo.append((*state,distance+1))
        if capped:break
    results=[]
    for key in sorted({key for key,weak in states}-seeds):
        # A longer fully resolved static chain is more useful than a shorter
        # heuristic chain, within the requested depth. Both are still static.
        state=(key,False) if (key,False) in states else (key,True)
        path=[]
        cur=state
        while states[cur] is not None:
            cur,edge=states[cur];path.append(edge)
        results.append((key,state[1],path))
    results.sort(key=lambda row:(row[1],not test_candidate(g.nodes[row[0]]),len(row[2]),row[0]))
    return results,dict(seeds=len(seeds),examined=examined,depth_boundary=depth_boundary,
                        visit_limit=capped,edge_limit=edge_limit)


class Anchors:
    def __init__(self,g):
        self.g=g
        self.remaining=MAX_SOURCE_BYTES
        self.cache={}

    def state(self,path):
        if not path:return 'unknown'
        if path in self.cache:return self.cache[path]
        result='unverified'
        try:
            n=self.g.nodes.get('file:'+path,{})
            p=local(self.g.root,path)
            size=p.stat().st_size
            if size>self.remaining:
                result='read_budget'
            elif n.get('content_sha256') or n.get('text_sha256'):
                self.remaining-=size
                if n.get('content_sha256'):
                    result='bytes_match' if sha(p)==n['content_sha256'] else 'changed'
                else:
                    text=read_text(self.g.root,path)
                    result=('text_match' if digest(text)==n['text_sha256'] else 'changed') if text is not None else 'unverified'
        except (OSError,ValueError,TypeError):
            result='unverified'
        self.cache[path]=result
        return result

    def edge(self,e):
        src=self.g.nodes[e['from']];dst=self.g.nodes[e['to']]
        return dict(from_id=identity(src),to_id=identity(dst),rel=e['rel'],how=e.get('how'),
                    recorded_line=e.get('line'),occurrences=e.get('n',1),basis=basis(e),
                    source_state=self.state(src.get('path')),target_state=self.state(dst.get('path')))


def report(g,args):
    if args.get('runtime_evidence') or args.get('routes'):
        raise ValueError('Witness mode is static; use files mode for runtime evidence or routes')
    target=resolve(g,args['query'])
    if target['kind'] not in ('file','symbol'):raise ValueError('Use a file or qualified symbol')
    depth=args.get('depth',4)
    if type(depth) is not int or not 1<=depth<=8:raise ValueError('Witness depth must be 1..8')
    limit=args.get('limit',15);offset=args.get('offset',0);budget=args.get('max_tokens',2048)
    if (type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or offset<0
            or type(budget) is not int or not 384<=budget<=8192):
        raise ValueError('Invalid witness limit, offset or token budget')
    results,bounds=walk(g,target,depth)
    # Bind paging to the visible reachable rows/edges, not the broad graph
    # metadata or any closed-profile path. This is not a source freshness seal.
    h=hashlib.sha256()
    h.update(wire([target['id'],depth,bounds]).encode('utf8'))
    for key,weak,path in results:
        h.update(wire([key,weak,[(e['from'],e['to'],e['rel'],e.get('line'),e.get('how'),e.get('n',1)) for e in path]]).encode('utf8'))
    revision=h.hexdigest()[:24]
    if args.get('since') and args['since']!=revision:
        raise ValueError('Witness page changed; restart from offset 0')
    count=counter(g.root)
    result=dict(mode='witnesses',query=identity(target),static_only=True,runtime_verified=False,
                tests_executed=False,snapshot='stored_graph_not_full_freshness_check',depth=depth,
                total=len(results),test_candidates=sum(test_candidate(g.nodes[k]) for k,_,_ in results),
                bounds=bounds,revision=revision,offset=offset,items=[],next_offset=None)
    def render():
        return wire(result)
    if count(render())>budget:
        tiny=wire(dict(mode='witnesses',static_only=True,error='budget_too_small'))
        if count(tiny)>budget:raise ValueError('Budget too small')
        return tiny
    anchors=Anchors(g)
    for index,(key,weak,path) in enumerate(results[offset:offset+limit],offset):
        node=g.nodes[key]
        witness=[anchors.edge(e) for e in path]
        states={e[k] for e in witness for k in ('source_state','target_state')}
        fresh=states.issubset({'bytes_match','text_match'})
        item=dict(consumer=identity(node),kind=node['kind'],test_candidate=test_candidate(node),
                  distance=len(path),confidence='stale_or_unverified' if not fresh else 'advisory' if weak else 'resolved_static',
                  anchor_state='matched' if fresh else 'stale_or_unverified',
                  witness_kind='static_graph_reachability',current_binding_verified=False,witness=witness)
        result['items'].append(item)
        result['next_offset']=index+1 if index+1<len(results) else None
        if count(render())>budget:
            result['items'].pop()
            result['next_offset']=index
            break
    if not result['items'] and offset<len(results):
        result['next_offset']=offset
        result['budget_blocked']=True
    if count(render())>budget:
        return wire(dict(mode='witnesses',static_only=True,error='budget_too_small'))
    return render()
