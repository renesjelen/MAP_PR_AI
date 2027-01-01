"""Bounded, deterministic candidate pages; cursors are hints, not authority.
Only already-visible graph candidates participate. Recheck source anchors.
"""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import PurePosixPath
from . import lexical

_TEST = re.compile(r'(^|/)(tests?/|test_)|(_test|\.test|\.spec)\.', re.I)
# General bilingual search vocabulary, used only for explicitly compared paths.
_ALIASES = {'чтен':'read', 'чита':'read', 'прочи':'read', 'сесси':'session',
            'отсут':'missing empty absent', 'тест':'test', 'запис':'write',
            'удале':'delete', 'найти':'find', 'сравн':'compare'}


def _key(n):
    return n['id'].partition(':')[2]


def _test(n):
    return bool(_TEST.search(n['path']))


def _parts(path):
    return {p.casefold() for p in PurePosixPath(path).parts[:-1]}


def facet_query(g, query):
    # Explicit simple identifiers that are also actual directory names are
    # discriminators; do not infer a directory or expand a broad monolingual query.
    raw = re.findall(r'[^\W_]+', query)
    terms = [w.casefold() for w in raw if w.isascii() and len(w)>=3
             and not any(c.isupper() for c in w[1:]) and w.casefold() not in lexical._STOP]
    path_parts = set().union(*(_parts(n['path']) for n in g.nodes.values()
                                if n.get('kind')=='file' and n.get('path'))) if g.nodes else set()
    facets = list(dict.fromkeys(w for w in terms if w in path_parts))
    if len(facets)<2:
        return query, []
    aliases = [v for w in raw for k,v in _ALIASES.items() if w.casefold().startswith(k)]
    return ' '.join([query,*aliases]), facets


def diverse(g, ordered, facets, details, query, expanded):
    """Reserve independent relevant entry points and tests in named components.

    This is ranking, never a proof of runtime calls. The rest of the ranked
    pool remains traversable in its original deterministic order.
    """
    words=set(lexical.tokens(expanded)); facet_words=set(facets)
    intent=words-facet_words-{'test','compare','find','missing','empty','absent'}
    specific=words-facet_words-{'test','compare','find'}
    rank={k:i for i,k in enumerate(ordered)}
    buckets={f:{False:[],True:[]} for f in facets}
    for key in ordered:
        n=g.nodes.get('sym:'+key)
        if not n or key not in details:
            continue
        names, matched, path_terms=details[key]
        if not (matched & specific):
            continue
        # First favor implementation intent and recognizable source evidence;
        # for tests, names indicating the requested condition help discriminate.
        for f in facets:
            if f not in _parts(n['path']):
                continue
            test=_test(n)
            if not test and n.get('sub') in ('class','module','constant'):
                continue
            priority=(-len(names & intent), -len(names & specific), -len(matched & specific), rank[key], key)
            buckets[f][test].append((priority,key))
    seeds=[]
    for role in (False,True):
        for f in facets:
            if buckets[f][role]:
                seeds.append(min(buckets[f][role])[1])
    return list(dict.fromkeys([*seeds,*ordered]))


def variants_order(g, ordered, query, focus):
    matches=[g.nodes['sym:'+k] for k in ordered if 'sym:'+k in g.nodes
             and g.nodes['sym:'+k]['label'].casefold()==query.casefold()]
    if len(matches)<=5 or any(_key(n).casefold()==query.casefold() for n in matches):
        return None
    prefer_tests=bool(re.search('test|тест|mock',focus,re.I))
    return sorted(matches,key=lambda n:(bool(focus) and focus.casefold() not in _key(n).casefold(),_test(n)!=prefer_tests))


def _fingerprint(g, args, nodes):
    # Bind cursor to the visible candidate ordering, root, profile, query and
    # indexed source stamps, not the requested page size. Root is hashed only.
    data=getattr(g,'data',{})
    f=[str(getattr(g,'root','')),args.get('profile'),args.get('query'),args.get('focus',''),bool(args.get('graph_rank')),
       data.get('source',{}),getattr(g,'_mtime',None),
       [(n['id'],n.get('line'),g.nodes.get('file:'+n['path'],{}).get('text_sha256')) for n in nodes]]
    return hashlib.sha256(json.dumps(f,ensure_ascii=False,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def _cursor(fingerprint, offset):
    return hashlib.sha256(f'{fingerprint}:{offset}'.encode()).hexdigest()[:32]


def _bounded(message,count,budget):
    return message if count(message)<=budget else '…'


def _page(g,args,nodes,rows,count,budget,head='',stale=False,notes=None):
    from .task_tools import _checked
    offset=args.get('offset',0); since=args.get('since')
    if type(offset) is not int or not 0<=offset<=len(rows) or (offset and not since) or (since and not offset):
        raise ValueError('Continuation requires both offset and since')
    finger=_fingerprint(g,args,nodes)
    if since and (since!=_cursor(finger,offset) or stale):
        raise ValueError('Continuation is stale or mismatched; restart query')
    # New sealed snapshots also reject added/removed files during continuation.
    if since and isinstance(getattr(g,'data',{}).get('source',{}).get('metadata'),dict):
        from .explore import graph_revision
        graph_revision(g,check_disk=True)
    prefix=([head] if head else [])+(['Часть индекса устарела; обновите перед продолжением.'] if stale else [])
    def render(items,end):
        hidden=len(rows)-end
        footer=[] if hidden==0 else [f'Скрыто: {hidden}. offset={end} since={_cursor(finger,end)}']
        return '\n'.join([*prefix,*items,*footer])
    selected=[]; checked=set(); end=offset
    for i in range(offset,len(rows)):
        line=rows[i]
        if count(render([*selected,line],i+1))>budget:
            break
        n=nodes[i]; path=n['path']
        if path not in checked:
            try:
                _checked(g,path)
            except (ValueError,OSError,KeyError,TypeError):
                return _bounded('Обновите индекс',count,budget)
            checked.add(path)
        selected.append(line);end=i+1
    if not selected and end<len(rows):
        return _bounded('Бюджет мал; увеличьте max_tokens.',count,budget)
    answer=render(selected,end)
    # Explanations are optional whole blocks; never displace a required key or continuation.
    for note in (notes or [])[offset:end]:
        if note and count(answer+"\n"+note)<=budget:answer+="\n"+note
    return _bounded(answer,count,budget)


def variant_page(g,ordered,query,focus,count,budget,args):
    from .task_tools import _checked
    matches=variants_order(g,ordered,query,focus)
    if matches is None:
        return None
    # An ambiguity list includes all exact matches, never just the first 100.
    try:
        for path in dict.fromkeys(n['path'] for n in matches):
            _checked(g,path)
    except (ValueError,OSError,KeyError,TypeError):
        return _bounded('Обновите индекс',count,budget)
    rows=[f"{_key(n)}:{n['line']}"+(' [test]' if _test(n) else '') for n in matches]
    return _page(g,dict(args,query=query,focus=focus),matches,rows,count,budget,
                 head=f'Точных совпадений: {len(matches)}, тестовых: {sum(map(_test,matches))}')


def candidate_page(g,ordered,args,reasons,count,budget,*,stale=False,facets=()):
    from .task_tools import resolve
    nodes=[];rows=[];notes=[];seen=set()
    for key in ordered:
        try:n=g.nodes.get('sym:'+key) or g.nodes.get('file:'+key) or resolve(g,key)
        except ValueError:
            stale=True;continue
        if n['id'] in seen:continue
        seen.add(n['id']);nodes.append(n)
        if n['kind']=='file':line=n['path']
        else:
            qual=_key(n).partition('::')[2] or n['label']
            # Keep established path:line + label navigation format followed by
            # a qualified key when labels are ambiguous.
            line=f"{n['path']}:{n['line']} {n['label']}"
            # The longstanding first-line format is retained; disambiguating
            # qualification is mandatory for candidates with identical path/label.
            ambiguous=sum(1 for peer in g.out.get('file:'+n['path'],()) if peer['rel']=='defines' and g.nodes.get(peer['to'],{}).get('label')==n['label'])>1
            if qual!=n['label'] and (facets or ambiguous):line+=f' [{qual}]'
        reason=reasons.get(key,'')
        if facets and reason:line+=f' — {reason}'
        notes.append(f'{len(rows)+1}. {reason}' if reason and not facets else '')
        rows.append(line)
    if not rows:return _bounded('Обновите индекс' if stale else 'Нет совпадений. Уточните имя.',count,budget)
    return _page(g,args,nodes,rows,count,budget,stale=stale,notes=notes)