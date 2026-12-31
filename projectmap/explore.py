"""Stateless evidence-first navigation for questions and saved source positions.

This tool does not evaluate expressions, import project modules or guess a
runtime implementation from spelling. Natural-language ranking is a hypothesis.
A confirmed target must be readable through get_symbol_source, with the same
snapshot revision and transition evidence; the client can send source_request.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import PurePosixPath

from .brief import wire
from .budget import counter
from .config import private, load_config
from .freshness import differences, local, sha


def navigation_authority(g):
    """Fail closed before source/receipt reads under a current canonical authority."""
    from .config import load_config_public
    from .scope import authority, ERROR
    scope = authority(g.root, load_config_public(g.root))
    if scope is not None:
        try:
            # This existing guard verifies current authority stamp, sealed receipt
            # and canonical pinned inventory before checking any source bytes.
            g.scope_stamp()
            if authority(g.root,load_config_public(g.root)) != scope:
                raise ValueError(ERROR)
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
            raise ValueError(ERROR) from None
    return scope


def graph_revision(g, *, check_disk=False, observed=False):
    """Fingerprint exactly the visible snapshot and bind it to this root.

    No raw absolute root, closed path or file contents are returned. The
    unscoped check detects newly added/removed files and configuration changes;
    a scoped view reads only its visible pinned paths. Saved files only.
    """
    if check_disk:
        scope = navigation_authority(g)
        if scope is not None:
            # No unscoped differences walk, no observation-origin/private trace
            # read. Current exact authority pins are the only readable sources.
            from .scope import ERROR, authority
            from .config import load_config_public
            if observed:
                raise ValueError("Observed dispatch has no active-scope evidence proof")
            try:
                for path, expected in scope.pins.items():
                    # Re-evaluate authority before each source read: a narrowing
                    # after a prior pin was read cannot expose a later old pin.
                    if authority(g.root,load_config_public(g.root)) != scope:
                        raise ValueError(ERROR)
                    if sha(local(g.root,path)) != expected:
                        raise ValueError(ERROR)
                    if authority(g.root,load_config_public(g.root)) != scope:
                        raise ValueError(ERROR)
                if navigation_authority(g) != scope:
                    raise ValueError(ERROR)
            except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
                raise ValueError(ERROR) from None
        elif hasattr(g,'profile_paths'):
            try:
                for n in g.nodes.values():
                    if n['kind']=='file' and (not n.get('content_sha256') or
                            sha(local(g.root,n['path']))!=n['content_sha256']):
                        raise ValueError('Обновите индекс: снимок области изменён')
            except OSError as exc:
                raise ValueError('Обновите индекс: снимок области изменён') from exc
        else:
            try:
                diff=differences(g.root,g.data,load_config(g.root))
                if observed:
                    # An explicitly verified observed receiver has its own exact
                    # Python source-set and trace guard. A fresh capture may add
                    # report JSON directly under .projectmap after graph build.
                    # These added auxiliary reports are not source authority.
                    # Never ignore modifications/removals of existing graph
                    # files, any Python/config/authority change, or other paths.
                    from .freshness import metadata
                    from .observed import auxiliary_trace_paths
                    authority=set(metadata(g.root)) | set(g.data.get("source",{}).get("metadata",{}))
                    auxiliary=auxiliary_trace_paths(g)-authority
                    diff["added"]=[p for p in diff["added"] if p not in auxiliary]
                if any(diff.values()):
                    raise ValueError('Обновите индекс: снимок проекта изменён')
            except OSError as exc:
                raise ValueError('Обновите индекс: снимок проекта недоступен') from exc
    encoder=json.JSONEncoder(ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    h=hashlib.sha256()
    for chunk in encoder.iterencode([str(g.root.resolve()),g.data]):
        h.update(chunk.encode('utf8'))
    return h.hexdigest()


def proof_digest(data):
    """Hash the source range, file fingerprint and actual transition, not text."""
    fields=('path','span','file_sha256','at','via','scip','observed','call_site')
    raw=json.dumps({k:data[k] for k in fields if k in data},sort_keys=True,
                   ensure_ascii=False,separators=(',',':')).encode('utf8')
    return hashlib.sha256(raw).hexdigest()


def _describe(n, basis):
    return {'path':n['path'],'symbol':n['id'].split('::',1)[-1],
            'span':[n.get('line'),n.get('end_line') or n.get('line')],'basis':basis}


def _exact(g, query):
    """Do not treat substring/lexical matches as exact symbols."""
    q=query.strip().replace('\\','/')
    hits=[n for n in g.nodes.values() if n['kind']=='symbol' and
          q in (n['label'],n['id'][4:],n['id'].partition('::')[2])]
    if not hits:
        hits=[n for n in g.nodes.values() if n['kind']=='symbol' and n.get('lang')=='bsl' and
              q.casefold() in (n['label'].casefold(),n['id'][4:].casefold())]
    return hits


def _path(g, candidate):
    p=PurePosixPath(candidate)
    if (p.is_absolute() or '..' in p.parts or ':' in candidate or private(candidate)
            or 'file:'+candidate not in g.nodes):
        raise ValueError('Файл недоступен в области поиска')
    return candidate


def _position(g, at):
    if not isinstance(at,str) or not re.fullmatch(r'[^:\r\n]+:[1-9][0-9]{0,8}',at):
        raise ValueError('Укажите at в формате путь:номер строки')
    path,_,number=at.replace('\\','/').rpartition(':')
    return _path(g,path),int(number)


def _node_at(g,path,number):
    options=[n for n in g.nodes.values() if n['kind']=='symbol' and n.get('path')==path and
             n.get('line',0)<=number<=(n.get('end_line') or n.get('line',0))]
    if not options:
        return []
    size=min((n.get('end_line') or n['line'])-n['line'] for n in options)
    return [n for n in options if (n.get('end_line') or n['line'])-n['line']==size]


def _related(g,n,checked):
    from .paths import is_test_path
    actions=[]
    checks=[]
    seen=set()
    ids=[n['id'],'file:'+n['path']]
    for ident in ids:
        for incoming,edges in ((False,g.out.get(ident,())),(True,g.inc.get(ident,()))):
            for edge in edges:
                relation=edge['rel']
                other=g.nodes.get(edge['from' if incoming else 'to'])
                if not other or not other.get('path') or relation not in {
                        'calls','calls_ref','calls_api','handles','handled_by','runs','covers','renders'}:
                    continue
                key=(other['id'],relation)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    checked(g,other['path'])
                except (ValueError,OSError,KeyError):
                    continue
                item={'path':other['path'],'line':other.get('line'),'symbol':other.get('label'),
                      'relation':relation,'direction':'in' if incoming else 'out',
                      'basis':'graph_candidate','inferred':edge.get('how') in ('unique','url_only') or relation=='calls_ref'}
                if relation=='covers' or is_test_path(other['path']):
                    if len(checks)<8:
                        checks.append(dict(item,executed=False))
                elif len(actions)<8:
                    actions.append(item)
    return actions,checks


def _classification(exc):
    # Existing verified navigation APIs distinguish causes in their bounded
    # errors. Preserve refusal categories without echoing private paths.
    msg=str(exc).lower()
    if any(t in msg for t in ("ambiguous", "occurrence", "independent call binding")):
        return "ambiguous", "navigation_not_proven"
    if any(t in msg for t in ('обновите индекс','не соответствует','снимок','ревизи')):
        return 'stale','source_or_revision_changed'
    if any(t in msg for t in ('однозначн','переопределение','конфликт','уточните','расходится')):
        return 'ambiguous','navigation_not_proven'
    return 'blocked','source_or_provider_unavailable'


def _entry_hints(g):
    """Visible graph context for an unmatched question, never a proof."""
    from .paths import is_test_path
    ranked=[]
    for n in g.nodes.values():
        if n.get('kind') != 'symbol' or not n.get('line') or is_test_path(n['path']):
            continue
        links=set()
        for incoming,edges in ((False,g.out.get(n['id'],())),(True,g.inc.get(n['id'],()))):
            for e in edges:
                if e.get('rel') not in ('calls','calls_api','handles','handled_by','covers','runs') or e.get('how') in ('unique','url_only'):
                    continue
                other=g.nodes.get(e['from' if incoming else 'to'])
                if other and other.get('path') != n['path']:
                    links.add(other['id'])
        if links:
            ranked.append((-len(links),n['path'],n['id'],n))
    return [dict(_describe(n,'visible_graph_entry_candidate'),inspect_query=n['id'][4:])
            for _,_,_,n in sorted(ranked)[:4]]


def explore(g,args):
    from .task_tools import _checked, _key, get_symbol_source
    from .python_calls import dotted
    from .lexical import rank

    active_scope = navigation_authority(g)
    if active_scope is not None and args.get("receiver") is not None:
        raise ValueError("Observed dispatch has no active-scope evidence proof")
    budget=args.get('max_tokens',1024)
    if type(budget) is not int or not 384<=budget<=8192:
        raise ValueError('Проверьте max_tokens')
    count=counter(g.root)
    q=args.get('query','')
    at=args.get('at')
    receiver=args.get('receiver')
    if not isinstance(q,str) or len(q)>1000 or (not q.strip() and not at):
        raise ValueError('Укажите query или at')
    if "at_utf16" in args and (not at or not q.strip()):
        raise ValueError("at_utf16 requires at and exact call spelling")
    if receiver is not None and (not at or not isinstance(receiver,str)):
        raise ValueError('receiver требует at')
    revision=graph_revision(g)
    row={'status':'not_found','revision':revision,'revision_scope':'saved_files',
         'target':None,'alternatives':[],'actions':[],'checks':[],'tests_executed':False}
    def finish():
        for key in ('checks','actions','entry_candidates','alternatives'):
            while row.get(key) and count(wire(row))>budget:
                row[key].pop()
                row['partial']=True
        if count(wire(row))<=budget:
            return wire(row)
        # A tiny budget must never disguise a confirmation without its evidence.
        return wire(dict(status='blocked',revision=revision,reason='budget',
                         target=None,alternatives=[],actions=[],checks=[]))
    try:
        # Observed calls recheck the selected current trace below.
        graph_revision(g,check_disk=True,observed=bool(receiver and receiver!="?"))
    except (ValueError,OSError):
        row.update(status='stale',reason='source_or_revision_changed')
        return finish()

    def confirm(n, request, basis):
        req=dict(request,with_revision=True,max_tokens=2048)
        if args.get('profile'):
            req['profile']=args['profile']
        try:
            data=json.loads(get_symbol_source(g,req))
            if data.get("view") == "advisory":
                row.update(status="hypothesis", reason="independent_binding_unproven",
                           declaration=data.get("declaration"))
                return finish()
            if data.get("view") == "route":
                continuation=dict(req, expected_revision=data["expected_revision"],
                                  expected_proof=data["expected_proof"])
                continuation.pop("max_tokens",None)
                row.update(status="route_confirmed", reason="source_budget",
                           route=data, source_request=continuation,
                           next_action="retry_with_explicit_source_budget")
                return finish()
            if data.get("view") == "details_required":
                row.update(status="blocked", reason="source_budget")
                return finish()
            if not data.get('lines') or not data.get('file_sha256') or not data.get('span'):
                raise ValueError('Нет проверенной выборки')
            # A source-confirmed result can still be partial; the exact reader
            # remains responsible for pagination, not the navigation summary.
            if n is None:
                # Match by provenance range from the verified reader; never
                # choose a definition by label alone.
                candidates=[x for x in g.nodes.values() if x['kind']=='symbol' and
                            x.get('path')==data['path'] and x.get('line')==data['span'][0]]
                if len(candidates)!=1:
                    row.update(status='ambiguous',reason='several_symbols_share_source_line',
                               alternatives=[_describe(x,'matching_source_line') for x in candidates[:5]])
                    return finish()
                n=candidates[0]
            if n['path']!=data['path'] or n.get('line')!=data['span'][0]:
                raise ValueError('Нет проверенного диапазона')
            new=graph_revision(g,check_disk=True,observed=bool(data.get("observed")))
            if revision!=new:
                row.update(status='stale',reason='source_or_revision_changed')
                return finish()
        except (ValueError,OSError,KeyError,TypeError,json.JSONDecodeError) as exc:
            status,reason=_classification(exc)
            row.update(status=status,reason=reason)
            return finish()
        proof={k:data[k] for k in ('via','scip','observed','call_site') if k in data}
        if 'observed' in proof:
            basis='observed_dispatch'
        elif proof.get('call_site',{}).get('binding_status') == 'native_local_definition':
            basis='native_local_definition'
        elif proof.get('scip',{}).get('status') in ('resolved','confirmed'):
            basis='scip'
        elif 'via' in proof:
            basis='verified_python_import'
        req.update(expected_revision=revision,expected_proof=proof_digest(data))
        target=_describe(n,basis)
        target.update(span=data['span'],file_sha256=data['file_sha256'])
        actions,checks=_related(g,n,_checked)
        row.update(status='confirmed',target=target,evidence=proof,source_request=req,
                   actions=actions,checks=checks)
        return finish()

    if at is not None:
        try:
            path,number=_position(g,at)
            text=_checked(g,path)
        except (ValueError,OSError,KeyError) as exc:
            status,reason=_classification(exc)
            row.update(status=status,reason=reason)
            return finish()
        q=q.strip()
        if not q:
            if path.endswith('.py'):
                try:
                    tree=ast.parse(text)
                    calls=[dotted(n.func) for n in ast.walk(tree) if isinstance(n,ast.Call) and
                           getattr(n,'lineno',0)==number]
                except (SyntaxError,RecursionError):
                    row.update(status='blocked',reason='source_parse_failed')
                    return finish()
                if len(calls)>1:
                    # Even repeated names on one line remain distinct sites.
                    row.update(status='ambiguous',reason='multiple_calls_at_line',
                               alternatives=[{'query':name,'basis':'call_syntax'} for name in calls[:5] if name])
                    return finish()
                if calls and not calls[0]:
                    row.update(status='blocked',reason='call_syntax_not_supported')
                    return finish()
                if calls:
                    q=calls[0]
            if not q:
                candidates=_node_at(g,path,number)
                if len(candidates)==1:
                    return confirm(candidates[0],{'query':_key(candidates[0])},'containing_definition')
                row.update(status='ambiguous' if candidates else 'not_found',
                           alternatives=[_describe(n,'containing_definition') for n in candidates[:5]])
                return finish()
        request=dict(query=q,at=f'{path}:{number}')
        if 'at_utf16' in args:
            request['at_utf16']=args['at_utf16']
        if receiver=='?':
            try:
                choices=json.loads(get_symbol_source(g,dict(request,receiver='?',max_tokens=512)))
                values=choices.get('receivers',[])
                row.update(status='ambiguous' if len(values)>1 else 'hypothesis' if values else 'not_found',
                           reason='choose_observed_receiver',
                           alternatives=[{'receiver':v,'basis':'observed_receiver'} for v in values[:5]])
            except (OSError,ValueError,KeyError) as exc:
                status,reason=_classification(exc)
                row.update(status=status,reason=reason)
            return finish()
        if receiver is not None:
            request['receiver']=receiver
        result=confirm(None,request,'verified_call')
        # Preserve the exact reader refusal; only append visible name candidates
        # as hypotheses. Do not select one when call binding is unresolved.
        if row['status']=='ambiguous':
            leaf=q.rsplit('.',1)[-1]
            candidates=_exact(g,leaf)
            row['alternatives']=[_describe(n,'name_only') for n in candidates[:5]]
            return finish()
        return result

    q=q.strip()
    if '::' in q:
        try:
            _path(g,q.partition('::')[0].replace('\\','/'))
        except ValueError:
            row.update(status='blocked',reason='source_outside_scope')
            return finish()
    hits=_exact(g,q)
    if len(hits)==1:
        return confirm(hits[0],{'query':_key(hits[0])},'exact_symbol')
    if hits:
        row.update(status='ambiguous',reason='multiple_exact_symbols',
                   alternatives=[_describe(n,'exact_name') for n in hits[:5]])
        return finish()
    ranked,reasons,stale=rank(g,q,_checked)
    if stale:
        row.update(status='stale',reason='source_or_revision_changed')
        return finish()
    # Natural-language answers rank evidence, but do not claim a target.
    row['alternatives']=[dict(_describe(g.nodes['sym:'+key],reasons.get(key,'lexical')),inspect_query=key) for _,key in ranked[:5]
                         if 'sym:'+key in g.nodes]
    if row['alternatives']:
        row.update(status='hypothesis',reason='lexical_question',next='Inspect exact candidate with get_symbol_source(query=inspect_query); hypotheses are not proofs.')
    else:
        row['entry_candidates']=_entry_hints(g)
        if row['entry_candidates']:
            row['next']='No matching words; inspect a visible entry candidate or use precise identifier/file path.'
    return finish()
