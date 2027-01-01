import json
import pytest
from projectmap import following, adapter_aiohttp, adapter_env
from projectmap.fact_cache import FactCache

SAMPLE = """import os
from aiohttp import web
class Settings(BaseSettings):
    token: str
def handler(request):
    return os.getenv('PORT', 'omit-value')
routes = [web.get('/one', handler)]
"""


def graph(root, full=False):
    reply = following.once(root, full=full)
    data = json.loads((root/reply['graph']).read_bytes())
    del data['built_at'], data['source']['seconds']
    return data


def test_reuse_and_refresh(tmp_path, monkeypatch):
    file = tmp_path/'routes.py'
    file.write_text(SAMPLE, 'utf8')
    first = graph(tmp_path)
    assert '/one' in str(first) and 'PORT' in str(first) and 'TOKEN' in str(first)
    with monkeypatch.context() as patch:
        def fail(*args):
            pytest.fail('unchanged Python parsed again')
        patch.setattr(adapter_aiohttp, '_routes', fail)
        patch.setattr(adapter_env, '_observations', fail)
        (tmp_path/'other.md').write_text('hello','utf8')
        graph(tmp_path)
    file.write_text(SAMPLE.replace('/one','/two').replace('PORT','HOST'), 'utf8')
    new = graph(tmp_path)
    assert '/two' in str(new) and '/one' not in str(new)
    assert new == graph(tmp_path, True)


def test_duplicate_registration(tmp_path):
    for name in ('b.py','a.py'):
        (tmp_path/name).write_text(SAMPLE,'utf8')
        cached = graph(tmp_path)
    assert cached == graph(tmp_path, True)


def test_invalid_observation(tmp_path):
    cache = FactCache(tmp_path, {'metadata':{}}, {})
    cache.new['x.py'] = [[], '']
    cache.observations['env:x.py'] = [[], [['HOST','',True]]]
    expected = [('PORT','',2)]
    assert cache.scan('env','x.py',(str,str,int),lambda:expected) == expected


def test_edit_during_output(tmp_path, monkeypatch):
    file = tmp_path/'app.py'
    file.write_text(SAMPLE,'utf8')
    graph(tmp_path)
    state = tmp_path/following.HOME/'state.json'
    old = state.read_bytes()
    write = following.atomic_text
    def race(dest,text):
        write(dest,text)
        if dest.name == 'map.html':
            file.write_text(SAMPLE.replace('/one','/two'),'utf8')
    file.write_text(SAMPLE+'\n','utf8')
    monkeypatch.setattr(following,'atomic_text',race)
    with pytest.raises(ValueError,match='изменился'):
        graph(tmp_path)
    assert state.read_bytes()==old
