from pathlib import Path
import json
import subprocess
import pytest
from projectmap.mcp_server import Graph
from projectmap.freshness import update,verify,ATLAS
from projectmap.workflow import dispatch
from projectmap.knowledge_tools import lookup
from projectmap.knowledge import collect,summary
from projectmap.build import build_graph
from projectmap.config import load_config
from projectmap.context import tracked_files

def write(root,p,s):
    path=root/p
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(s,'utf8')
    return path

def call(root,name,**kwargs):
    return json.loads(dispatch(name,Graph(root,root/'.projectmap/out/graph.json',lazy=True),kwargs))

def sample(root):
    write(root,'docs/project-map/manifest.yaml',"""nodes:
- {id: first, kind: page, path: src/ui.py, title: '<i>Welcome</i>'}
- {id: second, path: 'src/ui.py#page', auto: true}
- {id: other, path: missing.py}
edges:
- {from: first, to: second, relation: renders}
- {from: second, to: first, relation: returns}
""")
    write(root,'docs/project-map/stand.yaml',"""items:
- {path: src, kind: code}
- {path: tool, optional: true}
- {path: demo, optional: false}
- {path: .env, purpose: NEVER_EXPOSE}
- {path: ../outside, purpose: NEVER_EXPOSE}
machine:
- {name: NEVER_EXPOSE}
""")
    write(root,'docs/PROJECT-MAP.md','## 13. Инварианты\n- Keep flow '+chr(96)+'test_view.py'+chr(96)+'\n## 14. More\n- skip\n')
    write(root,'docs/DECISIONS.md','## Design\n### Keep the screen\nBecause clients depend on it.\n~~~\n### not a decision\n~~~\n')
    write(root,'src/project_index/graph.py',"raise RuntimeError('No execution')\nSUBSYSTEMS=(('src','app'),('src/project_index','index'))\n")
    write(root,'src/ui.py','def page():\n    return 42\n')

def test_documents_before_index(tmp_path):
    sample(tmp_path)
    start=call(tmp_path,'agent_start')
    stats=start['overview']['knowledge']
    assert stats['concepts']==3 and stats['auto']==1 and stats['unresolved']==1
    assert stats['invariants']==stats['decisions']==1 and stats['missing_required']==1
    assert not start['required_rules'] and not stats['enforced']
    assert not (tmp_path/'.projectmap').exists()
    assert call(tmp_path,'project_knowledge',mode='invariant')['items'][0]['guards']==['test_view.py']
    assert call(tmp_path,'project_knowledge',mode='decision')['items'][0]['line']==2
    assert call(tmp_path,'project_knowledge',query='because clients')['total']==1
    assert call(tmp_path,'project_knowledge',mode='concept',offset=1,limit=1)['next_offset']==2
    r=call(tmp_path,'project_knowledge',mode='inventory')
    assert r['total']==3 and 'NEVER_EXPOSE' not in str(r)
    assert 'enforced' in call(tmp_path,'applicable_rules')['documented_invariants']['summary']
    with pytest.raises(ValueError):call(tmp_path,'entity_atlas',query='first')
    assert not (tmp_path/'.projectmap').exists()

def test_distinct_concepts_and_drift(tmp_path):
    sample(tmp_path)
    assert update(tmp_path)==0
    assert verify(tmp_path)['ok']
    g=json.loads((tmp_path/'.projectmap/out/graph.json').read_text('utf8'))
    nodes={n['id']:n for n in g['nodes']}
    assert nodes['manifest:first']['path']==nodes['manifest:second']['path']=='src/ui.py'
    assert nodes['file:src/ui.py']['group']=='app' and nodes['file:src/project_index/graph.py']['group']=='index'
    assert any(e['rel']=='m:renders' and e['line']==6 for e in g['edges'])
    assert call(tmp_path,'entity_atlas',query='first')['items'][0]['counts']['m:renders']==1
    assert 'NEVER_EXPOSE' not in json.dumps(g.get('knowledge'))
    assert (tmp_path/ATLAS).is_file()
    write(tmp_path,ATLAS,'changed')
    assert not verify(tmp_path)['ok']
    write(tmp_path,'docs/DECISIONS.md','## New choice\n')
    with pytest.raises(ValueError):call(tmp_path,'entity_atlas',query='first')
    assert call(tmp_path,'project_knowledge',mode='decision')['items'][0]['title']=='New choice'

def test_custom_sources_priority_and_switch(tmp_path):
    sample(tmp_path)
    write(tmp_path,'my.yaml','nodes: [{id: manual, path: src/ui.py}]\n')
    cfg=write(tmp_path,'.projectmap/config.yaml','knowledge: {manifest: my.yaml}\ngroups: {src: custom}\n')
    graph=build_graph(tmp_path,load_config(tmp_path))
    assert next(n for n in graph['nodes'] if n['id']=='file:src/ui.py')['group']=='custom'
    assert graph['knowledge']['concepts'][0]['id']=='manual'
    cfg.write_text('knowledge: {enabled: false}\n','utf8')
    assert not lookup(tmp_path,{})['summary']['enabled']
    cfg.write_text('knowledge: {manifest: ../other.yaml}\n','utf8')
    assert lookup(tmp_path,{})['summary']['issues']>=1

@pytest.mark.parametrize('bad',[
 'nodes: [{id: x, id: y}]','nodes: [{id: x}, {id: x}]','nodes: [&e {id: x}, *e]',
 'nodes: !!python/object/apply:print [danger]','nodes: [{id: x, path: ../oops}]',
 'nodes: [{id: x, path: .env}]','nodes: []\nedges: [{from: x, to: y}]'])
def test_untrusted_declarations(tmp_path,bad):
    write(tmp_path,'docs/project-map/manifest.yaml',bad)
    assert lookup(tmp_path,{})['summary']['issues']==1
    assert not lookup(tmp_path,{})['summary']['links']

def test_plain_project(tmp_path):
    write(tmp_path,'tool.py','def run():\n    return 1\n')
    assert lookup(tmp_path,{})['total']==0
    assert update(tmp_path)==0
    assert call(tmp_path,'entity_atlas',query='run')['total']==1
    assert call(tmp_path,'entity_atlas',query='GET /absent')['total']==0

def test_entity_routes(tmp_path):
    for module,method in [('pages','get'),('json','get'),('rename','patch'),('remove','delete')]:
        write(tmp_path,module+'.py','from fastapi import APIRouter\nrouter=APIRouter()\n@router.'+
              method+'("/p/{id}")\ndef '+module+'(id):\n    return id\n')
    write(tmp_path,'tests/test_page.py','def test_one(client):\n    client.get("/p/12")\n')
    assert update(tmp_path)==0
    routes=call(tmp_path,'entity_atlas',query='GET /p/12')
    assert routes['ambiguous'] and len(routes['items'])==2
    assert all(n['ambiguous_test_sites']==1 and 'covers' not in n['counts'] for n in routes['items'])
    for verb in ['PATCH','DELETE']:
        record=call(tmp_path,'entity_atlas',query=verb+' /p/12')
        assert record['total']==1 and 'covers' not in record['items'][0]['counts']

def test_git_historical_lines(tmp_path):
    def git(*args):
        subprocess.run(['git','-C',str(tmp_path),'-c','user.name=Test','-c','user.email=test@example.invalid',
            '-c','commit.gpgsign=false','-c','core.hooksPath=disabled',*args],capture_output=True,check=True)
    git('init')
    write(tmp_path,'a.py','def original():\n    return 1\n')
    git('add','a.py')
    git('commit','-m','first function')
    write(tmp_path,'a.py','def original():\n    return 2\n')
    git('commit','-am','updated calculation')
    assert update(tmp_path)==0
    entries=call(tmp_path,'function_history',query='a.py::original')['commits']
    assert [r['subject'] for r in entries]==['updated calculation','first function']
    write(tmp_path,'a.py','def original():\n    return 3\n')
    assert update(tmp_path)==0
    with pytest.raises(ValueError):call(tmp_path,'function_history',query='original')


def test_suggest_only_confirmable_commands(tmp_path):
    write(tmp_path,'src/api.py','raise Exception("never run")\n')
    write(tmp_path,'scripts/start.ps1','throw "never run"')
    write(tmp_path,'AGENTS.md',chr(96)+'python -m src.api all'+chr(96)+'\n'+chr(96)+'scripts/start.ps1'+chr(96)+'\n'+
          chr(96)+'python -m absent'+chr(96)+'\n'+chr(96)+'python -m src.api all && echo no'+chr(96))
    first=call(tmp_path,'agent_start')
    assert [c['command'] for c in first['commands']]==['python -m src.api all','scripts/start.ps1']
    assert all(not c['verified'] and c['line'] for c in first['commands'])
    assert not first['commands_executed']


def test_columns_and_atlas(tmp_path):
    write(tmp_path,'storage.py','from sqlalchemy import Column, Integer\nclass Team(Base):\n    __tablename__="teams"\n    code=Column(Integer)\n')
    assert update(tmp_path)==0
    cols=call(tmp_path,'entity_atlas',mode='column',query='teams.code')
    assert cols['items'][0]['path']=='storage.py' and cols['items'][0]['line']==4
    assert 'teams' in (tmp_path/ATLAS).read_text('utf8')
    assert 'atlasKind' in (tmp_path/'.projectmap/out/map.html').read_text('utf8')


def test_live_inventory_and_disabled_import(tmp_path):
    sample(tmp_path)
    assert lookup(tmp_path,{'mode':'missing'})['total']==3
    (tmp_path/'demo').mkdir()
    assert lookup(tmp_path,{'mode':'missing'})['total']==2
    write(tmp_path,'.projectmap/config.yaml','knowledge: {enabled: false}\n')
    assert not call(tmp_path,'agent_start')['overview']['knowledge']['enabled']
    assert call(tmp_path,'project_knowledge')['total']==0
