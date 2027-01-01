"""Task IDs, paths and receipts must stay portable before touching disk."""
import hashlib
import os
import pytest
from projectmap import worklog,orientation

@pytest.mark.parametrize('name',['CON','prn','aux','NUL','COM1','lpt9'])
def test_reserved_task_path_and_receipt(name,tmp_path,monkeypatch):
    with pytest.raises(ValueError):worklog.identifier(name)
    with pytest.raises(ValueError):orientation.scope_path(tmp_path,'folder/'+name+'.txt')
    if os.name!='nt':
        home=worklog.folder(tmp_path,'legitimate-task');home.mkdir(parents=True)
        artifact=home/(name+'.log');artifact.write_bytes(b'observed')
        receipt={'artifact':artifact.name,'artifact_sha256':hashlib.sha256(artifact.read_bytes()).hexdigest(),'observed':'observed'}
        assert not worklog.valid_artifact(tmp_path,'legitimate-task',receipt)
    # Windows cannot create a named device path. On either platform, reject
    # the reserved name before resolving or inspecting the filesystem.
    def no_storage(*args,**kwargs):raise AssertionError('reserved path touched storage')
    monkeypatch.setattr(worklog,'folder',no_storage)
    monkeypatch.setattr(orientation,'local',no_storage)
    assert not worklog.valid_artifact(tmp_path,'legitimate-task',{'artifact':name+'.log','artifact_sha256':hashlib.sha256(b'observed').hexdigest(),'observed':'observed'})
    with pytest.raises(ValueError):orientation.document(tmp_path,name+'.txt')

def test_legitimate_portable_names_and_receipt(tmp_path):
    assert worklog.identifier('console')=='console'
    assert orientation.scope_path(tmp_path,'folder/console.txt')=='folder/console.txt'
    home=worklog.folder(tmp_path,'legitimate-task');home.mkdir(parents=True)
    artifact=home/'console.log';artifact.write_bytes(b'observed')
    assert worklog.valid_artifact(tmp_path,'legitimate-task',{'artifact':artifact.name,'artifact_sha256':hashlib.sha256(artifact.read_bytes()).hexdigest(),'observed':'observed'})
