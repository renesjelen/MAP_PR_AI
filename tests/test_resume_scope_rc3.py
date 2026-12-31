"""Outside-plan recovery is an explicit, snapshot-bound decision."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
import pytest
from projectmap.freshness import update
from projectmap.workflow import dispatch
from projectmap.mcp_server import Graph

TOOL=Path(__file__).resolve().parents[1]
def call(root,name,save=False,**args):
    return json.loads(dispatch(name,Graph(root,root/'.projectmap/out/graph.json',lazy=True),args,save=save))

@pytest.fixture
def ready(tmp_path):
    p=shutil.copytree(TOOL/'examples/continuity',tmp_path/'scope')
    assert update(p)==0
    call(p,'task_prepare',True,task='S',paths=['main.py'])
    return p

def edit(root,name='docs/unplanned.md',body='outside scope'):
    p=root/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(body,'utf8')
    return p

def decision(root):
    return call(root,'change_review',True,task='S',scope_decisions={'docs/unplanned.md':'include: agreed scope extension'})

def test_stale_review_and_explicit_scope(ready):
    p=ready
    edit(p,'main.py',(p/'main.py').read_text('utf8')+'\n# planned edit\n')
    call(p,'change_review',True,task='S')
    assert call(p,'task_resume',task='S')['next_tool']=='update'
    out=edit(p)
    before=call(p,'task_resume',task='S')
    assert before['stage']=='scope_review_required' and before['next_tool']=='change_review'
    assert before['change_context']['scope_review']==dict(status='required',total=1,unresolved=1)
    assert 'different_sources' in before['review']['blockers']
    obs=call(p,'change_context',task='S')
    assert obs['outside_plan']['items']==['docs/unplanned.md'] and obs['next_tool']=='change_review'
    call(p,'change_review',True,task='S')
    assert 'scope_review_required' in call(p,'task_complete',task='S')['blockers']
    preview=call(p,'change_review',task='S',scope_decisions={'docs/unplanned.md':'include: preview'})
    assert preview['scope_decisions'] and call(p,'task_resume',task='S')['next_tool']=='change_review'
    assert preview['scope_review']['unresolved']==1 and preview['next_tool']=='change_review'
    assert '--save' in preview['action'] and 'before update or tests' in preview['action']
    for invalid in ({},{'docs/unplanned.md':'include:'},{'wrong.md':'include: reason'},{'docs/unplanned.md':'include: good','wrong.md':'include: reason'}):
        with pytest.raises(ValueError):call(p,'change_review',True,task='S',scope_decisions=invalid)
    decision(p)
    res=call(p,'task_resume',task='S')
    assert res['next_tool']=='update' and res['change_context']['scope_review']['unresolved']==0
    out.write_text('further change','utf8')
    assert call(p,'task_resume',task='S')['next_tool']=='change_review'
    decision(p)
    assert update(p)==0
    res=call(p,'task_resume',task='S')
    assert res['stage']=='checks_pending' and res['change_context']['scope_review']['status']=='recorded'

def test_revert_and_paginated_count(ready):
    p=ready
    extras=[edit(p,f'docs/extra-{n:02}.md') for n in range(13)]
    result=call(p,'change_context',task='S',offset=12,limit=1)
    assert result['outside_plan']['total']==13 and len(result['outside_plan']['items'])==1
    assert result['scope_review']['unresolved']==13 and result['stage']=='scope_review_required'
    for x in extras:x.unlink()
    call(p,'change_review',True,task='S')
    assert call(p,'task_resume',task='S')['stage']=='checks_pending'

def test_agent_start_and_actual_cli(ready):
    p=ready
    edit(p)
    call(p,'change_review',True,task='S')
    raw=call(p,'agent_start',task='S')['continuation']
    assert raw['stage']=='scope_review_required' and raw['next_tool']=='change_review'
    cmd=[sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'call','--root',str(p),'--no-models','task_resume','--task','S']
    proc=subprocess.run(cmd,capture_output=True,text=True,encoding='utf8')
    assert proc.returncode==0,proc.stderr
    actual=json.loads(proc.stdout)
    assert actual['next_tool']=='change_review' and actual['change_context']['outside_plan']['total']==1

def test_outside_premature_update_stays_unresolved(ready):
    p=ready
    edit(p)
    call(p,'change_review',True,task='S')
    assert update(p)==0
    r=call(p,'task_resume',task='S')
    assert r['stage']=='scope_review_required' and r['next_tool']=='change_context'
    ctx=call(p,'change_context',task='S')
    assert ctx['scope_review']['unresolved']==1 and 'before update or tests' in ctx['action']
    assert 'scope_review_required' in call(p,'task_complete',task='S')['blockers']



def test_compact_mcp_and_scope_narrowing(ready,monkeypatch):
    from copy import deepcopy
    from projectmap import mcp_server
    from projectmap.portable import configure
    p=ready
    edit(p,'docs/unplanned.md','SECRET_BODY_845')
    call(p,'change_review',True,task='S')
    for attr in ('SERVER_NAME','TOOLS','HANDLERS','INSTRUCTIONS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    configure(p,None)
    def ask(name,**args):
        msg=dict(id=14,jsonrpc='2.0',method='tools/call',params=dict(name=name,arguments=args))
        result=mcp_server.handle(msg,Graph(p,p/'.projectmap/out/graph.json',lazy=True))
        return result['result']
    result=ask('agent_start',task='S',max_tokens=384)
    assert not result['isError']
    r=json.loads(result['content'][0]['text'])
    state=r.get('state',r)
    assert state['stage']=='scope_review_required' and state['next_tool']=='change_review'
    assert state['outside_plan']==1 and state['scope_review']['unresolved']==1
    (p/'.projectmap/config.yaml').write_text('ignore:\n  - docs/unplanned.md\n','utf8')
    assert update(p)==0
    for name in ('agent_start','task_resume','change_context'):
        result=ask(name,task='S')
        assert result['isError']
        answer=json.dumps(result)
        assert 'unplanned.md' not in answer and 'SECRET_BODY_845' not in answer
