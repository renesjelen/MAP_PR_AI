import json
import pytest
import sqlite3
from projectmap.federation import Federation
from projectmap.port_observations import compare,sha


def put(path,data):
    path.write_text(json.dumps(data),encoding='utf8')
    return path


def test_federated_scope_and_collision(tmp_path):
    for key in ('one','two'):
        d=tmp_path/key;d.mkdir()
        (d/'api.py').write_text('def call():\n    return 1 # SECRET_'+key+'\n',encoding='utf8')
    (tmp_path/'one'/'client.py').write_text('from api import call\ndef consume():\n    return call()\n',encoding='utf8')
    manifest=put(tmp_path/'manifest.json',{'projects':{'one':{'root':'one','imports':{'api':'two'}},'two':{'root':'two'}}})
    scope=put(tmp_path/'scope.json',{'generation':1,'allow':['one','two']})
    session=Federation(manifest,scope)
    first=session.dispatch({'operation':'build'})
    assert first['ok'] and len(first['map']['edges'])==1
    assert first['map']['edges'][0]['to']['project_id']=='two'
    put(scope,{'generation':2,'allow':['one']})
    assert session.dispatch({'operation':'read','receipt':first['receipt']})=={'ok':False,'error':'not available'}
    assert 'SECRET_two' not in json.dumps(session.dispatch({'operation':'export'}))
    assert session.dispatch({'operation':'summary'})['project_count']==1
    put(scope,{'generation':3,'allow':['one','two']})
    assert session.dispatch({'operation':'build'})['map']==first['map']


def test_port_first_divergence_and_identical_control(tmp_path):
    seed=tmp_path/'seed.sqlite'
    with sqlite3.connect(seed) as db: db.execute('CREATE TABLE test(id INTEGER)')
    inputs=put(tmp_path/'inputs.json',{'seed_db':'seed.sqlite','seed_db_sha256':sha(seed)})
    plan=put(tmp_path/'plan.json',{'input':'inputs.json','input_sha256':sha(inputs),'steps':[['x','first'],['x','second']]})
    build=tmp_path/'build.py';build.write_text('# specimen')
    state={'http':[200,{}],'rows':[],'relations':[],'files':{},'side_effects':0}
    left={'build':'build.py','build_sha256':sha(build),'input_sha256':sha(inputs),'initial_db_sha256':sha(seed),'plan_sha256':sha(plan),
          'steps':[{'case':'x','step':i,'observed':dict(state)} for i in ('first','second')]}
    a=put(tmp_path/'left.json',left);b=put(tmp_path/'right.json',left)
    assert compare(plan,a,b)['ok']
    left['steps'][1]['observed']['side_effects']=1
    put(b,left)
    result=compare(plan,a,b)
    assert not result['ok'] and result['first_divergence']['step']=='second'

    seed.write_bytes(b'changed')
    with pytest.raises(ValueError,match='database digest'): compare(plan,a,b)
