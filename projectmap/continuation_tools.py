"""Explicit local reports. No automatic history capture or execution."""
import json
import re

from . import worklog
from .config import load_config
from .context import tracked_files
from .freshness import local, sha
from .release import require
from .scope import _public_stamp


def explain(root, path, line):
    from .continuity import previous, tasks
    from .handoff_bundle import _worktree_git, _worktree_vs_head
    require(path in tracked_files(root, config=load_config(root)) and line > 0, 'Unknown source')
    source = local(root, path)
    before = sha(source)
    raw = _worktree_git(root, ['rev-parse', 'HEAD'])
    head = (raw or '').strip()
    require(re.fullmatch('[a-f0-9]{40,64}', head), 'Git HEAD unavailable')
    state = _worktree_vs_head(root, [path], {'head': head}, False)
    require(state['status'] == 'OBSERVED_VISIBLE', 'Git state unavailable')
    changed = any(state[k] for k in ('net_changed', 'unstaged_changed', 'staged_changed', 'untracked'))
    result = dict(path=path, line=line, commit=None, candidates=[], attribution='UNKNOWN')
    if changed:
        return dict(result, reason='working_file_changed')
    blame = _worktree_git(root, ['blame', '--no-textconv', '--porcelain', '-L',
                                 f'{line},{line}', head, '--', path])
    require(blame and re.fullmatch('[a-f0-9]{40,64}', blame.split()[0]), 'Line unavailable')
    result['commit'] = blame.split()[0]
    for item in tasks(root):
        task = item['task']
        plan = worklog.latest(root, task, 'plan')
        handoff = worklog.latest(root, task, 'handoff')
        if not plan or not handoff or path not in plan['data'].get('requested', []):
            continue
        worklog.require_visible_history(root, [plan, handoff])
        snapshot = previous(root, handoff)
        if snapshot and snapshot['files'].get(path) == before:
            result['candidates'].append(dict(task=task, checkpoint=handoff['inputs'],
                                              basis='planned_path_and_matching_file'))
    require(sha(source) == before and _worktree_git(root, ['rev-parse','HEAD']) == raw,
            'Source changed during lookup')
    return result


def summarize(run):
    events = run['events']
    require(isinstance(events, list) and events, 'Expected events')
    seen = set(run['known_files'])
    result = dict(calls=0, repeated_reads=0, tokens=0, first_edit=None,
                  first_validation=None, repair_after_failure=None, elapsed_ms=0)
    failed = False
    for step, event in enumerate(events, 1):
        require(isinstance(event,dict), 'Invalid event')
        kind = event['kind']
        require(kind in ('read','edit','check','map','tool','finish')
                and (kind == 'finish') == (step == len(events)), 'Invalid event order')
        for field in ('input_tokens','output_tokens','ms'):
            value = event[field]
            require(type(value) is int and value >= 0, 'Invalid cost')
            result['elapsed_ms' if field == 'ms' else 'tokens'] += value
        result['calls'] += int(kind != 'finish')
        if kind == 'read':
            require(isinstance(event['path'],str) and event['path'].strip(), 'Invalid read path')
            result['repeated_reads'] += int(event['path'] in seen)
            seen.add(event['path'])
        elif kind == 'edit':
            require(all(isinstance(event[k],str) and event[k].strip() for k in ('before','after')), 'Invalid edit identity')
            if event['before'] != event['after']:
                result['first_edit'] = result['first_edit'] or step
                if failed and not result['repair_after_failure']:
                    result['repair_after_failure'] = step
        elif kind == 'check':
            require(type(event['passed']) is bool, 'Expected check outcome')
            failed = not event['passed']
            result['first_validation'] = result['first_validation'] or step
    require(type(events[-1]['success']) is bool, 'Expected external outcome')
    result['reported_success'] = events[-1]['success']
    return result


def pair(left, right):
    try:
        for key in ('checkpoint','task','model','budget','known_files'):
            require(left[key] == right[key], 'Mismatched '+key)
        require(all(isinstance(left[k], str) and left[k].strip() for k in ('checkpoint','task','model'))
                and type(left['budget']) is int and left['budget'] > 0
                and isinstance(left['known_files'], list)
                and all(isinstance(p, str) and p.strip() for p in left['known_files'])
                and len(set(left['known_files'])) == len(left['known_files'])
                and all(isinstance(run['condition'], str) and run['condition'].strip()
                        for run in (left,right))
                and left['condition'] != right['condition'], 'Invalid comparison')
        a, b = summarize(left), summarize(right)
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError('Malformed takeover record') from exc
    return dict(left=a, right=b, token_delta=b['tokens']-a['tokens'],
                independent_acceptance=False)


def report(root, args):
    stamp = _public_stamp(root)
    require(stamp[1] is None, 'Requires ordinary local scope')
    if args.cmd == 'explain-line':
        data = explain(root, args.path, args.line)
    elif args.cmd == 'ts-links':
        from .ts_links import links
        data = links(root, args.index)
    else:
        def load(name):
            path = local(root, name)
            require(path.is_file() and path.stat().st_size <= 4000000, 'Invalid run file')
            return json.loads(path.read_bytes())
        data = pair(load(args.left), load(args.right))
    require(stamp == _public_stamp(root), 'Scope changed')
    return data
