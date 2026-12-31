from pathlib import Path
from types import SimpleNamespace
import json
import zipfile

import pytest

from projectmap import __version__, launcher, descriptions, mcp_server
from projectmap.hybrid import LocalVectors


def fake_wheel(tmp,version=__version__):
    path=tmp/('projectmap-'+version+'-py3-none-any.whl')
    with zipfile.ZipFile(path,'x') as out:
        out.writestr('projectmap-'+version+'.dist-info/METADATA',
                     'Metadata-Version: 2.4\nName: projectmap\nVersion: '+version+'\n')
    return path


def test_installed_config_exact_local_wheel(tmp_path,monkeypatch):
    monkeypatch.setattr(launcher,'PORTABLE',False)
    root=tmp_path/'Склад 1';root.mkdir()
    wheel=fake_wheel(tmp_path)
    a=SimpleNamespace(uvx_from=wheel,codex=False,history=False,no_models=True)
    _,data=launcher.settings(root,a)
    server=json.loads(data)['mcpServers']['map_pr_ai']
    assert server['command']=='uvx'
    assert server['args']==['--from',str(wheel), 'map-pr-ai','mcp','--root',str(root),'--no-models']
    assert '--history' not in server['args'] and '--codex' not in server['args']


def test_installed_config_no_registry_guess(tmp_path,monkeypatch):
    monkeypatch.setattr(launcher,'PORTABLE',False)
    a=SimpleNamespace(uvx_from=None,codex=False,history=False,no_models=True)
    with pytest.raises(ValueError,match='local-version.whl'):
        launcher.settings(tmp_path,a)
    with pytest.raises(ValueError,match='version'):
        launcher.local_wheel(fake_wheel(tmp_path,'0.20.0a1'))


def test_metadata_conflict_is_refused(tmp_path):
    path=tmp_path/('projectmap-'+__version__+'-py3-none-any.whl')
    with zipfile.ZipFile(path,'x') as out:
        out.writestr('projectmap-X.dist-info/METADATA','Name: wrong\nVersion: '+__version__+'\n')
    with pytest.raises(ValueError,match='metadata'):
        launcher.local_wheel(path)


def test_no_models_fails_before_network(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_NO_MODELS','1')
    def forbidden(*a,**kw):
        raise AssertionError('attempted model network call')
    vectors=LocalVectors(tmp_path,'bge-m3:latest')
    monkeypatch.setattr(vectors.http,'open',forbidden)
    monkeypatch.setattr(descriptions,'build_opener',forbidden)
    with pytest.raises(OSError,match='disabled'):
        vectors.request('tags')
    with pytest.raises(OSError,match='disabled'):
        descriptions.local('api/v1/models')


def test_mcp_notice_saved_file_only():
    assert 'несохранённые буферы редактора недоступны' in mcp_server.INSTRUCTIONS
