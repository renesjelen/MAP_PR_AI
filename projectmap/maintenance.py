"""One read-only freshness view and explicit owner-local maintenance path."""
from __future__ import annotations
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path

from . import freshness as V
from .config import load_config_public


def report(root:Path, health=None, *, exact=False):
    """No writes, no model queries. Public view does not expose cache/source paths."""
    try:
        cfg=load_config_public(root)
        checked=health if health is not None else V.verify_public(root)
        pending=V.local(root,V.PRIMARY_PENDING).is_file()
        exists=V.local(root,cfg.graph).is_file()
        structure=('pending' if pending else 'missing' if not exists else 'current' if checked.get('ok') else
                   'stale' if checked.get('stale_inputs') or checked.get('status')=='changed' else 'unverified')
        from .scope import authority
        scoped=authority(root,cfg) is not None
        if scoped:enrichment={'state':'scope_disabled'}
        elif not cfg.description_model or not cfg.description_paths:enrichment={'state':'structural_only'}
        elif structure!='current':enrichment={'state':'waiting_for_structure'}
        else:
            from .enrichment import status
            value=status(root,exact=exact)
            layers={}
            for name,layer in value.get('layers',{}).items():
                if layer['enabled']:
                    verified=layer.get('verified')
                    # Identifier match is not a source fingerprint proof.
                    layers[name]={'eligible':layer['eligible'],'verified':verified,
                                  'pending':max(0,layer['eligible']-verified) if isinstance(verified,int) else None,
                                  'state':layer['state']}
            state=value.get('state','blocked')
            enrichment={'state':state,'layers':layers,'model_revision_verified':False,
                        'next':'enrich --max-items 200' if state not in ('structural_only','blocked') else None}
        return {'structure':structure,'enrichment':enrichment,'parsing':checked.get('parsing') if structure=='current' else None,'read_only':True,'models_requested':False,
                'next':'maintain --apply' if structure!='current' or (checked.get('parsing') or {}).get('grammar_errors') or (checked.get('parsing') or {}).get('cache_signature')=='unrecorded' else None}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return {'structure':'unverified','enrichment':{'state':'blocked'},'read_only':True,'models_requested':False,'next':'verify'}


def run(root:Path, *, apply=False, enrich=False, max_items=None):
    """Owner CLI only. Explicit apply; never start services or install hooks."""
    if enrich and not apply:raise ValueError('--enrich requires --apply')
    if max_items is not None and (not enrich or type(max_items) is not int or max_items<1):raise ValueError('--max-items requires --enrich and a positive integer')
    if enrich and max_items is None:raise ValueError('--enrich requires a bounded --max-items')
    if enrich and os.getenv('PROJECTMAP_NO_MODELS')=='1':raise ValueError('Models are disabled; omit --enrich')
    if enrich:
        from .scope import authority
        cfg=load_config_public(root)
        if authority(root,cfg) is not None or not cfg.description_model or not cfg.description_paths:
            raise ValueError('Enrichment not configured or not allowed in this scope')
    before=report(root,exact=True)
    if not apply:return before
    # Structural publication is not coupled to potentially slow inference.
    # The environment is restored before a separately authorized enrichment.
    prior=os.environ.get('PROJECTMAP_NO_MODELS');out=io.StringIO()
    try:
        os.environ['PROJECTMAP_NO_MODELS']='1'
        if before['structure']!='current' or (before.get('parsing') or {}).get('grammar_errors') or (before.get('parsing') or {}).get('cache_signature')=='unrecorded':
            with redirect_stdout(out):code=V.update(root)
            if code!=0:raise ValueError('Structural update failed; verify before retry')
    finally:
        if prior is None:os.environ.pop('PROJECTMAP_NO_MODELS',None)
        else:os.environ['PROJECTMAP_NO_MODELS']=prior
    after=report(root,exact=True)
    result={'before':before,'after':after,'applied':bool(out.getvalue()),'read_only':False,'models_requested':False}
    if out.getvalue():result['publication']=json.loads(out.getvalue().splitlines()[-1])
    if enrich:
        if after['structure']!='current' or after['enrichment']['state'] in ('scope_disabled','structural_only','blocked'):
            raise ValueError('Enrichment not available for current structure or scope')
        from .enrichment import resume
        result['enrich']=resume(root,max_items=max_items);result['model_requests_permitted']=True;result['models_requested']=None
        result['after']=report(root,exact=True)
    return result
