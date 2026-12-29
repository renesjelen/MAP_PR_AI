from pathlib import Path
import json
import pytest
from projectmap.architecture import partition,attach
from projectmap.config import Config,parse_config
from projectmap.freshness import update,verify,sha
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch
from projectmap.following import once

GRAPH='.projectmap/out/graph.json'

def write(root,files):
    for rel,source in files.items():
        p=root/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(source,'utf8')

def call(root,name='architecture_map',**args):
    return json.loads(dispatch(name,Graph(root,root/GRAPH,lazy=True),args))

def setup(root):
    write(root,{'pkg/api/views.py':'from pkg.core.work import run\ndef open_view():return run()',
                'pkg/api/web.py':'def show():return 2',
                'pkg/api/__init__.py':'',
                'pkg/core/work.py':'def run():return 1',
                'pkg/core/model.py':'class Entry: pass',
                'pkg/core/__init__.py':'',
                'pkg/tests/test_view.py':'from pkg.api.views import open_view\ndef test_view():assert open_view()==1',
                'pkg/tests/test_work.py':'from pkg.core.work import run\ndef test_run():assert run()==1',
                'pkg/tests/test_empty.py':'def test_empty():pass',
                '.projectmap/config.yaml':'knowledge: {enabled: false}\nignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n'})
    assert update(root)==0

def test_links_files_tests_and_paging(tmp_path):
    setup(tmp_path)
    root=tmp_path
    r=call(root,limit=1)
    assert r['group_count']==3 and r['next_offset']==1 and r['grouping']=='auto'
    assert all(row['inferred'] for row in call(root)['items'])
    assert call(root,mode='files',query='pkg/api')['total']==3
    assert call(root,query=r'pkg\api\views.py')['items'][0]['group']=='pkg/api'
    row=call(root,mode='dependencies',query='pkg/core')['items'][0]
    assert row['source']=='pkg/api' and row['target']=='pkg/core' and row['relations']['imports']>=1
    assert not any(d['source']=='pkg/tests' for d in call(root,mode='dependencies')['items'])
    checks=call(root,mode='tests',query='pkg/core/work.py')
    assert not checks['tests_executed'] and checks['items'][0]['test']=='pkg/tests/test_work.py'
    assert call(root,query='absent')['total']==0
    assert call(root,'agent_start')['overview']['architecture']['total']==3
    assert call(root,'impact_analysis',paths=['pkg/api/views.py'])['components']['pkg/api']['direct']==['pkg/api/views.py']
    with pytest.raises(ValueError):call(root,mode='delete')
    with pytest.raises(ValueError):call(root,limit=0)

def test_second_client_can_read_working_architecture(tmp_path):
    setup(tmp_path)
    base=sha(tmp_path/GRAPH)
    write(tmp_path,{'pkg/queue/worker.py':'def start():pass','pkg/queue/__init__.py':''})
    with pytest.raises(ValueError):call(tmp_path)
    assert once(tmp_path)['status']=='current'
    r=call(tmp_path,query='pkg/queue')
    assert r['source']=='working' and r['items'][0]['files']==2 and sha(tmp_path/GRAPH)==base
    assert call(tmp_path,'agent_start')['overview']['architecture']['source']=='working'
    assert call(tmp_path,'project_overview')['architecture']['total']==4
    assert 'pkg/queue' in call(tmp_path,'impact_analysis',paths=['pkg/queue/worker.py'])['components']
    write(tmp_path,{'pkg/queue/worker.py':'def stop():pass'})
    with pytest.raises(ValueError):call(tmp_path)
    assert sha(tmp_path/GRAPH)==base

def test_explicit_and_legacy_rules(tmp_path):
    setup(tmp_path)
    cfg=tmp_path/'.projectmap/config.yaml'
    previous=cfg.read_text('utf8')
    cfg.write_text(previous+'groups: {pkg: all, pkg/api: UI}\n','utf8')
    assert update(tmp_path)==0
    result=call(tmp_path)
    assert {r['group'] for r in result['items']}=={'UI','all'}
    assert result['grouping']=='configured' and not any(r['inferred'] for r in result['items'])
    assert call(tmp_path,'impact_analysis',paths=['pkg/api/views.py'])['components']['UI']
    cfg.write_text(previous+'architecture: {mode: legacy}\n','utf8')
    assert update(tmp_path)==0
    assert call(tmp_path)['group_count']==1 and call(tmp_path)['grouping']=='legacy'

@pytest.mark.parametrize('bad',[False,{'mode':'anything'},{'min_files':True},{'min_files':1},{'model':'external'}])
def test_bad_options(bad):
    with pytest.raises(ValueError):parse_config({'architecture':bad})

def test_resource_inheritance_deploy_and_tiny_packages():
    names=['one/pages/a.html','one/pages/b.html','one/pages/c.html',
           'one/pages/fragments/x.html','one/pages/fragments/y.html','one/pages/fragments/z.html',
           'two/api/compose.yaml','two/lib/__init__.py','two/lib/handler.py','two/x/file.txt']
    got=partition(names,{},3)
    assert all(got[p][0]=='one/pages' for p in names[:6])
    assert got[names[6]][0]=='two/api' and got[names[7]][0]=='two/lib' and got[names[-1]][0]=='two'

def test_disjoint_code_with_weak_name_link_and_isolated_files():
    files=['m/'+n+'.ts' for n in 'abcdefgh']
    nodes=[dict(id='file:'+p,path=p,kind='file',group='m') for p in files]
    links=[{'from':nodes[a]['id'],'to':nodes[b]['id'],'rel':'imports'} for a,b in [(0,1),(0,2),(3,4),(3,5)]]
    links.append({'from':nodes[0]['id'],'to':nodes[3]['id'],'rel':'calls','how':'unique'})
    arch=attach(dict(nodes=nodes,edges=links),Config(),{},'documented')
    assert len(arch['groups'])==3 and not arch['dependencies']
    assert nodes[0]['group']==nodes[2]['group']!=nodes[3]['group']==nodes[5]['group']
    assert nodes[6]['group']==nodes[7]['group']=='m'
    assert any(g['links'].get('name_only')==1 for g in arch['groups'])

def test_flat_real_imports_and_stable_rebuild(tmp_path):
    flat={'entry.py':'from charge import total\ndef bill():return total()',
          'charge.py':'from cost import price\ndef total():return price()','cost.py':'def price():return 10',
          'image.py':'from raster import paint\ndef draw():return paint()',
          'raster.py':'from tint import color\ndef paint():return color()','tint.py':'def color():return 0'}
    write(tmp_path,flat)
    assert update(tmp_path)==0
    def assignment():
        return {r['path']:r['group'] for r in call(tmp_path,mode='files',limit=100)['items'] if r['path'] in flat}
    a=assignment()
    assert a['entry.py']==a['cost.py']!=a['image.py']==a['tint.py']
    assert update(tmp_path)==0 and assignment()==a and verify(tmp_path)['ok']
    assert 'Подсистемы и основания' in (tmp_path/'.projectmap/out/knowledge-atlas.md').read_text('utf8')

def test_single_link_does_not_invent_domains():
    files=['mod/'+str(i)+'.go' for i in range(40)]
    assert {x[0] for x in partition(files,{files[0]:{files[1]}},3).values()}=={'mod'}
