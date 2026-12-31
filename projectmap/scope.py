"""Canonical public authority. Release declarations are not client capabilities."""
from dataclasses import dataclass
from pathlib import Path
from copy import copy
import hashlib

from .config import Config, private

MODEL = '.projectmap/release.json'
ERROR = 'Access scope invalid or changed; update the map before a new query.'

@dataclass(frozen=True)
class Authority:
    name: str
    digest: str
    pins: dict


def authority(root, cfg=None):
    from .release import read_json, valid_sha, words, require
    from .freshness import local, sha
    try:
        root = root.resolve()
        path = local(root, MODEL)
        if not path.exists():
            return None
        if not path.is_file():
            raise ValueError(ERROR)
        before = sha(path)
        model = read_json(path)
        require(isinstance(model, dict) and model.get('schema') == 1, ERROR)
        profiles = model.get('profiles')
        active = model.get('active')
        require(isinstance(profiles, dict) and words(active) and active in profiles, ERROR)
        cfg = cfg or Config()
        for name, profile in profiles.items():
            require(words(name) and isinstance(profile, dict) and words(profile.get('version')), ERROR)
            pins = profile.get('pins')
            require(isinstance(pins, dict) and bool(pins), ERROR)
            for p, digest in pins.items():
                require(isinstance(p, str) and p and '\\' not in p and ':' not in p and
                        not any(x in ('', '.', '..') for x in p.split('/')) and
                        not private(p) and valid_sha(digest), ERROR)
                if name == active:
                    require(not cfg.is_ignored(p), ERROR)
        require(sha(path) == before, ERROR)
        return Authority(active, before, {p:d.lower() for p,d in profiles[active]['pins'].items()})
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        raise ValueError(ERROR) from None


def config(root, cfg):
    scope = authority(root, cfg)
    if scope is None:
        return cfg
    scoped = copy(cfg)
    scoped.scope_paths = frozenset(scope.pins)
    # Free-prose and generated model summaries are not proven scoped evidence.
    # Keep owner records privately; scoped graph never imports these implicitly.
    scoped.knowledge = {'enabled': False}
    scoped.groups = {}
    scoped.title = 'Active project map'
    scoped.ide = ''
    scoped.description_model = ''
    scoped.description_paths = []
    return scoped


def assert_profile(scope, requested):
    if scope is not None and requested is not None and requested != scope.name:
        raise ValueError('Requested profile is not available in the active authority')


def stamp(scope):
    return None if scope is None else dict(schema=1, active=scope.name, digest=scope.digest,
                                         dependencies='scope_limited', inactive_validation='INACTIVE_UNVERIFIED')


# Public worklog and model-dependent routes require separate provenance work.
# Block until they can prove their historical inputs belong to active authority.
def check_tool(root,name,args,handler):
    from .config import load_config_public
    scope=authority(root,load_config_public(root))
    assert_profile(scope,args.get('profile'))
    if scope is not None and (getattr(handler,'independent_read',False) or
            name in {'sessions','session_read','semantic_search','verify_task','structured_report'} or
            (getattr(handler,'workflow_read',False) and name not in {'project_health','agent_start','project_overview',
                'project_environment','project_commands','applicable_rules','task_prepare','impact_analysis','change_review',
                'task_resume','change_context','task_complete','agent_handoff','project_memory'} and not
             (name=='project_knowledge' and args.get('mode')=='annotations'))):
        raise ValueError('This view has no active-scope evidence proof')
    return scope


def _public_stamp(root):
    """Fingerprint public authority and config around dispatch, including independent reads."""
    from .config import CONFIG_PATH, load_config_public
    from .freshness import local, digest_or_none
    path = local(root, CONFIG_PATH)
    before = digest_or_none(path)
    scope = authority(root, load_config_public(root))
    if digest_or_none(path) != before:
        raise ValueError(ERROR)
    return before, scope


def guard_call(root, name, args, handler, invoke):
    """Never emit a result/error from a handler if public authority changed.

    Graph-backed handlers still MUST use Graph.guarded inside invoke.
    Independent reads cannot bypass the authority checks around invocation.
    """
    before = _public_stamp(root)
    check_tool(root, name, args, handler)
    if _public_stamp(root) != before:
        raise ValueError(ERROR)
    try:
        text = invoke()
    finally:
        try:
            if _public_stamp(root) != before:
                raise ValueError(ERROR)
        except Exception:
            # Suppress the handler's result and any exception containing old-scope data.
            raise ValueError(ERROR) from None
    return text
