"""Two apps may expose the same URL. Their tests are not interchangeable."""
import json
from pathlib import Path
import shutil

from projectmap.build import build_graph
from projectmap.config import Config
from projectmap.mcp_server import Graph
from projectmap.freshness import update, verify
from projectmap.workflow import dispatch


def sample(root, alt='/items/{key}'):
    for path in ('app','tests','web'):
        (root/path).mkdir()
    for module, verb, url in [('page','get','/items/{key}'), ('json_api','get',alt),
                              ('edit','post','/items/{key}'), ('ping','get','/ping')]:
        (root/'app'/f'{module}.py').write_text(
            'from fastapi import APIRouter, Depends\nrouter=APIRouter()\n'
            f'@router.{verb}("{url}")\n'
            f'def {module}(user=Depends(auth_{module})):\n    return 1\n', encoding='utf8')
    (root/'tests/test_http.py').write_text(
        'def test_page(client):\n    client.get(f"/items/{12}?limit=2")\n'
        'def test_edit(client):\n    client.post("/items/17")\n'
        'def test_delete(client):\n    client.delete("/items/17")\n'
        'def test_ping(client):\n    client.get("/ping")\n'
        'def test_text():\n    # client.get("/ping")\n    note = \'client.get("/ping")\'\n',encoding='utf8')
    (root/'web/main.js').write_text("fetch('/items/15',{method:'GET'});\nfetch('/ping',{method:'GET'});",encoding='utf8')
    return build_graph(root,Config())


def test_handlers_do_not_overwrite_auth_and_line(tmp_path):
    data=sample(tmp_path)
    nodes=[n for n in data['nodes'] if n['kind']=='route' and n['label']=='GET /items/{key}']
    assert len(nodes)==2
    assert {n['handler'] for n in nodes}=={'json_api','page'}
    for n in nodes:
        assert n['deps']=='auth_'+n['handler']
        assert n['path']=='app/'+n['handler']+'.py'
        assert [e['to'] for e in data['edges'] if e['rel']=='handles' and e['from']==n['id']]==['sym:'+n['path']+'::'+n['handler']]


def test_http_test_ambiguity_keeps_a_witness_without_coverage(tmp_path):
    data=sample(tmp_path)
    hits=[e for e in data['edges'] if e['rel']=='covers' and e.get('how')=='http']
    assert {e['from'].split('::')[-1] for e in hits}=={'test_edit','test_ping'}
    assert {e['to'].split('::')[-1] for e in hits}=={'edit','ping'}
    assert all(n.get('http_test_candidates')==[{'test':'sym:tests/test_http.py::test_page','line':2}]
               for n in data['nodes'] if n['kind']=='route' and n['sub']=='GET' and 'items/' in n['label'])
    assert len([e for e in data['edges'] if e['rel']=='calls_api' and e['how']=='url_only'])==2
    assert any(e.get('how')=='http_method' and e['to']=='route:GET /ping' for e in data['edges'])


def test_different_parameter_names_still_ambiguous(tmp_path):
    data=sample(tmp_path,'/items/{other}')
    assert not any(e['rel']=='covers' and e['from'].endswith('::test_page') for e in data['edges'])
    assert len([n for n in data['nodes'] if n.get('http_test_candidates')])==2


def test_onboarding_keeps_freshness_separate_and_proposals_advisory(tmp_path):
    root=tmp_path/'demo'
    shutil.copytree(Path(__file__).resolve().parents[1]/'examples/onboarding',root)
    (root/'nested').mkdir()
    sample(root/'nested')
    assert update(root)==0
    assert verify(root)['ok']
    g=Graph(root,root/'.projectmap/out/graph.json',lazy=True)
    def call(name,save=False,**args):
        return json.loads(dispatch(name,g,args,save=save))
    before=call('agent_start')
    assert before['health']['ok'] and not before['health']['descriptions']['complete']
    warn=call('project_health')['http_review']
    assert warn['groups']==1 and warn['test_sites']==1
    assert len(warn['examples'][0]['handlers'])==2
    call('record_lesson',True,task='EXAMPLE',source='README.md',paths=['src/cart.py'],summary='Probe both cases',reason='Two handlers')
    again=call('agent_start',task='EXAMPLE')
    assert again['lesson_review']=={'count':1,'enforced':False,'tool':'known_incidents','task':'EXAMPLE'}
    assert 'lesson_review' not in call('agent_start',task='OTHER')
    assert again['required_rules']==before['required_rules']
    assert not again['release_authorized'] and not again['commands_executed']
