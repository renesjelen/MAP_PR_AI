"""Predeclared streaming + authority intersection test; no user source/models."""
import json
from pathlib import Path
import pytest
from projectmap import fact_cache as fc
from projectmap.freshness import update,verify
from projectmap.primary_update import STATE,QUARANTINE
from test_scope_projection_dev01 import scenario,manifest,assert_nodisclosure,DENIED,MARKER


@pytest.mark.parametrize('storage_failure',[False,True])
def test_active_scope_streams_only_authorized_facts(tmp_path,monkeypatch,storage_failure):
    root,public,denied,profiles=scenario(tmp_path)
    manifest(root,'limited',profiles)
    actual=fc._stream_cache; calls=[]
    def audited_stream(root_arg,rel,value,limit):
        raw=json.dumps(value,ensure_ascii=False,separators=(',',':'))
        assert DENIED not in raw and MARKER not in raw
        calls.append(rel)
        if storage_failure:
            raise OSError('synthetic unavailable stream destination')
        return actual(root_arg,rel,value,limit)
    monkeypatch.setattr(fc,'_stream_cache',audited_stream)
    assert update(root)==0 and verify(root)['ok']
    assert calls and all(rel.startswith(fc.PRIMARY_STORE) for rel in calls)
    assert_nodisclosure(root)
    state=json.loads((root/STATE).read_bytes())
    if storage_failure: assert state['facts'] is None
    else:
        cache=root/(fc.PRIMARY_STORE+state['slot']+'.json')
        assert cache.is_file() and state['facts'] and DENIED.encode() not in cache.read_bytes()
    assert (root/QUARANTINE).is_dir()  # prior wider generation retained privately
