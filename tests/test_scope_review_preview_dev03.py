"""Frozen negative: read-only scope decision preview is not saved approval."""
from test_scope_workflow_dev03 import fixture,profiles,manifest,call,put,TARGET,EXTRA,TASK,DRAFT
from projectmap.freshness import update


def test_read_only_review_does_not_suggest_completion(tmp_path):
    root=fixture(tmp_path);manifest(root,'limited',profiles(root));assert update(root)==0
    call(root,'task_prepare',{'task':TASK,'paths':[TARGET]},save=True)
    put(root,EXTRA,'def extra():\n    return 2\n')
    preview=call(root,'change_review',{'task':TASK,'scope_decisions':{EXTRA:'include: '+DRAFT}})
    assert preview['outside_plan']==[EXTRA]
    assert preview['scope_review']=='required' and 'saved_record' not in preview
    assert not call(root,'task_complete',{'task':TASK})['ready_for_review']
    assert preview['next_tool']=='change_review',preview['next_tool']
