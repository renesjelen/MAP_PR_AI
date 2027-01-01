"""Public verification route parity and actual active/inactive ambiguity controls."""
import shutil
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest
from projectmap.freshness import update,verify,sha
from projectmap.row_annotations import prepare_legacy_adoption,anchors
from projectmap.config import load_config
from test_legacy_adoption_proof_scope_rc3 import (legacy,actual_mcp,put,TOOL,MD,GRAPH,LEFT,RIGHT,pinned_active_notes)

def views(root,requests):
    results=actual_mcp(root,requests)
    assert all(not x['isError'] for x in results),results
    return [json.loads(x['content'][0]['text']) for x in results]

@pytest.fixture
def pair(tmp_path):
    a=legacy(tmp_path/'with_hidden',profile=True)
    b=legacy(tmp_path/'without_hidden',profile=True,hidden_note=False)
    for p in (a,b):
        pinned_active_notes(p);assert update(p)==0
    assert (a/MD).read_text('utf8')==(b/MD).read_text('utf8')
    assert verify(a)['unfinished']==verify(b)['unfinished']
    return a,b

def test_orientation_routes_do_not_reveal_inactive_note(pair):
    a,b=pair
    req=[('project_health',{}),('agent_start',{})]
    x=views(a,req);y=views(b,req)
    assert x[0]['unfinished']==y[0]['unfinished'],(x[0],y[0])
    assert x[0]['descriptions']==y[0]['descriptions']
    assert x[1]['health']==y[1]['health'] and x[1]['health']['unfinished']==0
    assert RIGHT not in json.dumps(x) and 'INACTIVE_PRIVATE_NOTE_901' not in json.dumps(x)

def test_direct_tool_cli_verify_map_matches_mcp_public(pair):
    a,b=pair
    for p in (a,b):
        mcp=views(p,[('verify_map',{})])[0]
        proc=subprocess.run([sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'call','--root',str(p),'--no-models','verify_map'],
                            capture_output=True,text=True,encoding='utf8',timeout=40)
        assert proc.returncode==0,proc.stderr
        assert json.loads(proc.stdout)==mcp,(json.loads(proc.stdout),mcp)

def test_invalid_workflow_private_marker_not_in_public_errors(tmp_path):
    p=tmp_path
    put(p,'service.py','def f(): return 1\n')
    assert update(p)==0
    secret='.projectmap/private-sessions/SECRET_MARKER_902'
    put(p,'.projectmap/workflow.json',json.dumps({'schema':1,'checks':{secret:{'title':'broken'}}}))
    local=verify(p)
    assert secret in str(local['errors']) # explicit owner-local diagnostics remain
    req=[('verify_map',{}),('quality',{}),('project_health',{}),('agent_start',{})]
    result=actual_mcp(p,req)
    assert len(result)==len(req)
    for r in result:
        assert 'SECRET_MARKER_902' not in json.dumps(r),r

def add_inactive_routes(p):
    for name in ('a','b'):
        put(p,f'inactive/{name}.py','from fastapi import APIRouter\nrouter=APIRouter()\n@router.get("/same")\ndef handler():\n    return 1\n')

def add_inactive_ui(p):
    put(p,'inactive/client.js',"function loadInactive(){return fetch('/same',{method:'GET'});}\n")
    for folder in ('a','b'):
        put(p,f'inactive/{folder}/page.html','<button id="shared-go" onclick="loadInactive()">Go</button>\n')

def test_inactive_duplicate_routes_do_not_change_active_complete(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL/'assets/grammars'))
    p=legacy(tmp_path,profile=True,hidden_note=False)
    pinned_active_notes(p);assert update(p)==0
    before=views(p,[('verify_map',{'complete':True})])[0]
    assert before['ok'] and not before['scope_unresolved']
    add_inactive_routes(p);assert update(p)==0
    graph=json.loads((p/GRAPH).read_text('utf8'))
    nodes=[n for n in graph['nodes'] if n['kind']=='route' and n.get('label')=='GET /same']
    assert nodes==[] # inactive files are not indexed at all
    after=views(p,[('verify_map',{'complete':True})])[0]
    assert after==before,(before,after)

def test_inactive_ambiguous_ui_is_not_scope_unresolved_but_active_intersection_is(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL/'assets/grammars'))
    p=legacy(tmp_path,profile=True,hidden_note=False)
    pinned_active_notes(p);assert update(p)==0
    before=views(p,[('verify_map',{'complete':True})])[0]
    assert before['ok'] and not before['scope_unresolved']
    add_inactive_routes(p);add_inactive_ui(p);assert update(p)==0
    graph=json.loads((p/GRAPH).read_text('utf8'))
    aa,counts=anchors(graph,load_config(p))
    pair=('interface','page.html#shared-go')
    assert pair not in counts and pair not in aa
    after=views(p,[('verify_map',{'complete':True})])[0]
    assert after==before,(before,after)
    # Once one contributor actually enters the active profile, ambiguity is
    # a real scoped problem, not an inactive side-channel.
    model=p/'.projectmap/release.json';obj=json.loads(model.read_text('utf8'))
    for path in ('inactive/a/page.html','inactive/b/page.html','inactive/client.js'):
        obj['profiles']['left']['pins'][path]=sha(p/path)
    model.write_text(json.dumps(obj),'utf8')
    assert update(p)==0
    intersect,health,quality=views(p,[('verify_map',{'complete':True}),('project_health',{}),('quality',{'profile':'left'})])
    assert not intersect['ok'] and intersect['scope_unresolved']
    assert not health['descriptions']['complete'] and health['descriptions']['scope_unresolved']
    assert quality['scope_unresolved']

def test_importing_launcher_does_not_override_project_grammar_cache(tmp_path):
    env=dict(os.environ);env.pop('PROJECTMAP_GRAMMARS',None);env.pop('TIKTOKEN_CACHE_DIR',None)
    code=("import sys,os,json;from pathlib import Path;"
          "k=Path(sys.argv[1]);sys.path[:0]=[str(k/'runtime/packages'),str(k)];"
          "from projectmap import launcher,grammars;"
          "r=Path(sys.argv[2]);c=grammars.configure(r);"
          "print(json.dumps(dict(grammar=os.getenv('PROJECTMAP_GRAMMARS'),tokenizer=os.getenv('TIKTOKEN_CACHE_DIR'),cache=str(c),expected=str((r/grammars.CACHE_DIR).resolve()))))")
    proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(TOOL),str(tmp_path)],env=env,capture_output=True,text=True,encoding='utf8',timeout=40)
    assert proc.returncode==0,proc.stderr
    val=json.loads(proc.stdout)
    assert val['grammar'] is None and val['tokenizer'] is None and val['cache']==val['expected'],val


def test_explicit_portable_main_retains_bundled_asset_defaults(tmp_path):
    from projectmap.launcher import PORTABLE
    kit=TOOL
    root=tmp_path/'project';root.mkdir()
    if not PORTABLE:
        # Verify portable layout detection/settings on a staged source fixture;
        # the source-only GitHub checkout deliberately ships no binary runtime.
        kit=tmp_path/'portable-fixture';kit.mkdir()
        shutil.copytree(TOOL/'projectmap',kit/'projectmap',ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(TOOL/'map.py',kit/'map.py')
        (kit/'map.cmd').write_text('fixture')
        (kit/'runtime').mkdir();(kit/'runtime/python.exe').write_bytes(b'layout marker, never executed')
        (kit/'assets/grammars').mkdir(parents=True);(kit/'assets/tokenizer').mkdir()
    env=dict(os.environ);env.pop('PROJECTMAP_GRAMMARS',None);env.pop('TIKTOKEN_CACHE_DIR',None)
    code=("import sys,os,json;from pathlib import Path;"
          "k=Path(sys.argv[1]);sys.path[:0]=[str(k/'runtime/packages'),str(k)];"
          "from projectmap import launcher;"
          "assert launcher.main(['mcp-config','--root',sys.argv[2],'--no-models'])==0;"
          "print(json.dumps(dict(grammar=os.getenv('PROJECTMAP_GRAMMARS'),tokenizer=os.getenv('TIKTOKEN_CACHE_DIR'))))")
    proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(kit),str(root)],env=env,capture_output=True,text=True,encoding='utf8',timeout=40)
    assert proc.returncode==0,proc.stderr
    val=json.loads(proc.stdout.splitlines()[-1])
    assert Path(val['grammar'])==kit/'assets/grammars'
    assert Path(val['tokenizer'])==kit/'assets/tokenizer'
