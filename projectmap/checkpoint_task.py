"""Save an observed handoff without importing any private agent transcript."""
from . import worklog
from .config import load_config
from .context import tracked_files
from .freshness import local
from .scope import _public_stamp
from .release import require


def save(root,task,paths):
    public=_public_stamp(root)
    require(public[1] is None,'Checkpoint requires ordinary local task scope')
    plan=worklog.latest(root,task,'plan')
    require(plan is not None,'Save a task plan before checkpoint')
    from .continuity import resume
    from .mcp_server import Graph
    from .workflow import dispatch
    import json
    state=resume(root,task)
    cfg=load_config(root)
    visible=set(tracked_files(root,config=cfg))
    candidates=set(paths)
    if not paths:
        candidates.update(p for p in plan['data'].get('requested',[]) if p in visible and p.lower().endswith('.md'))
    require(candidates<=visible and len(candidates)<=32,'Supply up to 32 visible note paths')
    review=state.get('review',{})
    counts={}
    for status in review.get('checks',{}).values():
        counts[status]=counts.get(status,0)+1
    summary='Observed lifecycle stage: '+state['stage']+'. Recorded check counts: '+json.dumps(counts,sort_keys=True)
    next_step='Use '+state['next_tool']+' for task '+task+'. '+state['action']
    require(_public_stamp(root)==public,'Scope changed')
    g=Graph(root,local(root,cfg.graph),lazy=True)
    result=json.loads(dispatch('agent_handoff',g,dict(task=task,summary=summary,next=next_step[:1200],paths=sorted(candidates)),save=True))
    require(_public_stamp(root)==public,'Scope changed')
    from .checkpoint_cutoff import inspect
    fence=inspect(root,task,worklog.latest(root,task,'handoff'))
    return dict(result,observed_checkpoint=True,authored_goal_required=True,checkpoint_cutoff=fence,
                independent_acceptance=False,release_authorized=False)
