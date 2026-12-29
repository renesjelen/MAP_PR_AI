"""The contract is the text returned to a caller, not an internal approximation."""
import json
from pathlib import Path
import shutil
import pytest
from projectmap import brief,worklog,workflow
from projectmap.budget import counter
from projectmap.mcp_server import Graph,handle,tool_schemas
from projectmap.freshness import update,sha
from projectmap.task_tools import context_many

TOOL=Path(__file__).resolve().parents[1]
def graph(root):
    return Graph(root,root/'.projectmap/out/graph.json',lazy=True)
def ask(root,name='agent_start',**args):
    return json.loads(workflow.dispatch(name,graph(root),args))
def save(root,name,**args):
    return json.loads(workflow.dispatch(name,graph(root),dict(task='ABC',**args),save=True))
def call(root,name,args):
    msg=dict(id=14,jsonrpc='2.0',method='tools/call',params=dict(name=name,arguments=args))
    result=handle(msg,graph(root))
    assert 'result' in result and not result['result']['isError'],result
    text=result['result']['content'][0]['text']
    assert counter(root)(text)<=args.get('max_tokens',768)
    return json.loads(text)

@pytest.fixture
def root(tmp_path,monkeypatch):
    if (TOOL/'assets/tokenizer').is_dir():
        monkeypatch.setenv('TIKTOKEN_CACHE_DIR',str(TOOL/'assets/tokenizer'))
    path=shutil.copytree(TOOL/'examples/continuity',tmp_path/'пример')
    assert update(path)==0
    save(path,'task_prepare',paths=['main.py'])
    return path

def test_backwards_and_budget_across_tools(root,monkeypatch):
    from copy import deepcopy
    from projectmap import mcp_server
    from projectmap.portable import configure
    for attr in ('SERVER_NAME','TOOLS','HANDLERS','INSTRUCTIONS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    configure(root,None)
    schemas={s['name']:s['inputSchema']['properties'] for s in tool_schemas()}
    assert 'max_tokens' not in schemas['change_review']
    for name in brief.ENABLED:
        q={'query':'GET /books/42'} if name=='process_map' else {}
        full=ask(root,name,**q)
        assert not full.get('receipt') and 'view' not in full
        for n in [384,512,768,8192]:
            result=call(root,name,dict(q,max_tokens=n))
            assert result['partial'] and not result['release_authorized']
            if 'receipt' not in result:continue
            same=call(root,name,dict(q,max_tokens=n,since=result['receipt']))
            assert same['view']=='unchanged' and not same['sections']
            assert same['state']==result['state'] and same['reuse_receipt']
        assert ask(root,name,**q)==full


def test_changed_sections_and_fresh_client(root):
    old=ask(root,max_tokens=2048)
    assert old['state']['pending']==1 and old['sections']['checks'][0]['status']=='NOT RUN'
    (root/'added.py').write_text('pass','utf8')
    reply=ask(root,max_tokens=2048,since=old['receipt'])
    assert reply['view']=='delta' and reply['sections']['edits']==[dict(path='added.py',outside_plan=True)]
    assert 'checks' not in reply['sections']
    assert ask(root,max_tokens=2048,since=reply['receipt'])['view']=='unchanged'
    full=ask(root,max_tokens=2048)
    assert full['view']=='brief' and full['sections']['checks']
    assert {**old['sections'],**reply['sections']}==full['sections']
    (root/'added.py').unlink()
    restored=ask(root,max_tokens=2048,since=reply['receipt'])
    assert 'edits' in restored['removed']


def test_task_scope_budget_and_project_boundaries(root):
    a=ask(root,max_tokens=768)
    for args in [dict(task='ABC'),dict(task='OTHER'),dict(max_tokens=640)]:
        assert ask(root,since=a['receipt'],**args)['view']=='brief'
    copy=shutil.copytree(root,root.parent/'другой')
    assert ask(copy,max_tokens=768,since=a['receipt'])['view']=='brief'
    assert ask(root,'task_resume',max_tokens=768,since=a['receipt'])['view']=='brief'
    assert ask(root,max_tokens=768,since='bad')==a
    workflow.dispatch('task_prepare',graph(root),dict(task='B',paths=['main.py']),save=True)
    b=ask(root,max_tokens=768,since=a['receipt'])
    assert b['view']=='brief' and b['state']['choose_task'] and 'checks' not in b['sections']
    assert len(b['sections']['tasks'])==2

def test_review_and_bad_log_cannot_hide_behind_receipt(root):
    review=save(root,'change_review')
    home=worklog.folder(root,'ABC')
    f=home/'check.log'
    f.write_text('fixture only','utf8')
    evidence=dict(schema=1,task='ABC',snapshot=review['snapshot'],review_digest=review['review_digest'],
       checks={'rule/dispatch':dict(kind='manual',observer='fixture',status='PASS',log=f.name,sha256=sha(f))})
    (home/'evidence.json').write_text(json.dumps(evidence),'utf8')
    a=ask(root,'task_resume',max_tokens=1024)
    assert a['state']['pending']==0 and not a['release_authorized']
    f.write_text('bad','utf8')
    b=ask(root,'task_resume',max_tokens=1024,since=a['receipt'])
    assert b['state']['pending']==1 and b['sections']['checks'][0]['status']=='INVALID EVIDENCE'

def test_order_and_ambiguous_routes(root):
    a=ask(root,'process_map',query='GET /books/42',max_tokens=1536)
    if a['unit']=='bytes' and a['omitted'].get('routes'):return
    assert a['state']['routes']==2 and not a['state']['runtime_verified']
    assert {r['registration'][0]['position'] for r in a['sections']['routes']}=={1,2}
    assert ask(root,'process_map',query='GET /none',since=a['receipt'],max_tokens=1536)['view']=='brief'

def test_fallback_is_bounded_even_for_unusual_characters(root,monkeypatch):
    monkeypatch.setattr(brief,'counter',lambda _:lambda s:len(s.encode('utf8')))
    data=dict(stage='checks_pending',pending=7,task='Я'*1000,checks=dict(total=1,items=[dict(id='🎛'*500,status='NOT RUN')]))
    for n in [384,768,8192]:
        answer=brief.render(root,'change_context',dict(max_tokens=n),data)
        assert len(answer.encode('utf8'))<=n
        reply=json.loads(answer)
        assert reply['partial'] and reply.get('state',reply)['pending']==7 and reply['unit']=='bytes'
    for n in [0,True,383,8193]:
        with pytest.raises(ValueError):ask(root,max_tokens=n)

def test_batched_symbol_budget_and_no_writes(root):
    g=graph(root)
    g.reload()
    q=dict(queries=['book_page','book_data','remove_book'])
    base=context_many(g,q)
    short=context_many(g,dict(q,max_tokens=128))
    assert counter(root)(short)<=128 and (short==base or 'Неполный ответ' in short)
    assert context_many(g,dict(q,max_tokens=8192))==base
    before=sorted(p.name for p in worklog.folder(root,'ABC').iterdir())
    with pytest.raises(ValueError):save(root,'change_review',max_tokens=768)
    assert sorted(p.name for p in worklog.folder(root,'ABC').iterdir())==before

def test_empty_project_starts_without_index(tmp_path):
    a=ask(tmp_path,max_tokens=768)
    assert a['state']['stage']=='no_index'
    assert not (tmp_path/'.projectmap').exists()


def test_measure_is_read_only_and_counts_requests(root,monkeypatch):
    from copy import deepcopy
    from projectmap import mcp_server
    for attr in ('SERVER_NAME','TOOLS','HANDLERS','INSTRUCTIONS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    before={f:sha(f) for f in root.rglob('*') if f.is_file()}
    r=brief.measure(root,'ABC',1024)
    assert r['repeat_unchanged'] and r['same_task_stage_map_pending'] and not r['model_called']
    assert len(r['requests'])==5 and r['requests'][3]['text']<=1024
    assert r['requests'][4]['arguments']>r['requests'][3]['arguments']
    assert 0<r['lean_schema']<r['tools_schema']
    assert r['checks_total']==r['checks_shown']==1
    assert before=={f:sha(f) for f in root.rglob('*') if f.is_file()}
