"""Deterministic, query-seeded file ranking on an already scoped graph."""
from collections import defaultdict, Counter
import math


def relations(g):
    from .mcp_server import IMPACT_RELATIONS
    for edge in g.data['edges']:
        rel = edge['rel']
        if rel not in IMPACT_RELATIONS and rel != 'covers':
            continue
        a, b = (g.owner.get(edge[k]) for k in ('from','to'))
        if not a or not b or a == b:
            continue
        line = edge.get('line')
        if type(line) is not int:
            line = None
        yield a,b,rel,line


def rerank(g, ranked):
    """Preserve exact / vocabulary matches and the strongest lexical anchor."""
    ordered = list(dict.fromkeys(k for _,k in sorted(ranked)))
    if len(ordered)<2:
        return ordered
    anchor={}
    for key in ordered[:64]:
        for prefix in ('sym:', 'file:'):
            owner=g.owner.get(prefix+key)
            if owner:
                anchor[key]=owner
                break
    if not anchor:
        return ordered
    prior=Counter()
    for i,k in enumerate(ordered[:12]):
        if k in anchor:
            prior[anchor[k]]+=1/(1+i)
    if not prior:
        return ordered
    z=sum(prior.values())
    prior={k:v/z for k,v in prior.items()}
    adjacent=defaultdict(Counter)
    for a,b,rel,_ in relations(g):
        weight={'calls':1.,'calls_ref':.25,'imports':.5,'covers':.8}.get(rel,.6)
        adjacent[a][b]+=weight
        adjacent[b][a]+=weight*.65
    # Limit fan-out and downweight hubs. Restart on sinks.
    walk={}
    for node in sorted(adjacent):
        edges=adjacent[node]
        weights=[(dst,min(4.,edges[dst])/math.log2(2+len(adjacent[dst])))
                 for dst in sorted(edges,key=lambda k:(-edges[k],k))[:64]]
        mass=sum(v for _,v in weights)
        walk[node]=[(dst,v/mass) for dst,v in weights]
    score=prior
    for _ in range(8):
        new=Counter()
        restart=.25
        for src,weight in sorted(score.items()):
            if src not in walk:
                restart+=.75*weight
                continue
            for dst,p in walk[src]:
                new[dst]+=.75*p*weight
        for dst,weight in prior.items():
            new[dst]+=restart*weight
        score=new
    fixed={k for s,k in ranked if s<=-100}
    fixed.add(ordered[0])
    peak=max(score.values()) or 1
    def order(item):
        i,k=item
        return (0,i,k) if k in fixed else (1,-(.65/(1+i)+.35*score.get(anchor.get(k),0)/peak),k)
    return [k for _,k in sorted(enumerate(ordered[:64]),key=order)]+ordered[64:]


def impact_routes(g, origin, depth, limit=12):
    """One shortest static path per test. Does not represent executed tests."""
    from .task_tools import _checked
    parents=defaultdict(list)
    for src,dst,rel,line in relations(g):
        parents[dst].append((src,rel,line or 0))
    frontier={origin:[]}
    seen={origin}
    tests={}
    for level in range(depth+1):
        next_level={}
        for dst,chain in sorted(frontier.items()):
            for src,rel,line in sorted(parents[dst]):
                route=chain+[(src,rel,line)]
                if rel=='covers':
                    tests.setdefault(src,route)
                elif src not in seen and level<depth:
                    seen.add(src)
                    next_level[src]=route
        frontier=next_level
        if not frontier:
            break
    lines=[]
    valid={}
    for route in sorted(tests.values(),key=lambda x:(len(x),x))[:limit]:
        parts=[g.nodes[origin]['path']]
        for src,rel,line in route:
            parts.extend([' <-'+rel+'- ',g.nodes[src]['path']+(':'+str(line) if line else '')])
        for node in [origin]+[a for a,_,_ in route]:
            if node not in valid:
                try:
                    _checked(g,g.nodes[node]['path'])
                    valid[node]=True
                except (KeyError,ValueError,OSError,TypeError):
                    valid[node]=False
        fresh=all(valid[n] for n in [origin]+[a for a,_,_ in route])
        lines.append(('STATIC' if fresh else 'HISTORIC_OR_UNKNOWN')+' '+''.join(parts))
    if len(tests)>limit:
        lines.append('… ещё путей к тестам: '+str(len(tests)-limit))
    return lines or ['Нет статического пути к тесту в заданной глубине']
