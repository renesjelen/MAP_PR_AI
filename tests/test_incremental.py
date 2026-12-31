"""Differential checks against clean working builds, including interrupted publication."""
import json
import os
import subprocess
from pathlib import Path
import pytest
from projectmap import following as follow, fact_cache
from projectmap.freshness import sha


def read(p):
    return json.loads(p.read_bytes())


def setup(root):
    root.mkdir()
    (root/'lib.py').write_bytes(b'def post():\n    return 1\n')
    (root/'main.py').write_bytes(b'from lib import post\n\ndef run():\n    return post()\n')
    (root/'model.py').write_bytes(b'class A:\n    def go(self): return 1\n')
    return root


def normalized(root, answer):
    graph = read(root/answer['graph'])
    graph.pop('built_at')
    graph['source'].pop('seconds')
    return graph


def compare(root, ref):
    actual = follow.once(root)
    expected = follow.once(ref, full=True)
    assert normalized(root,actual)==normalized(ref,expected)
    assert actual['processes']==expected['processes']
    assert actual['behavior']==expected['behavior']
    return actual['cache']


def test_deltas(tmp_path):
    a,b = (setup(tmp_path/n) for n in ('a','b'))
    assert compare(a,b)['parsed']==3
    assert not follow.once(a)['rebuilt']
    for name, value, count in [
            ('lib.py',b'def post():\n    return 2\n',1),
            ('copy.py',b'def post():\n    return 3\n',1),
            ('lib.py',None,0),
            ('other.py',b'def post():\n    return 2\n',1),
            ('main.py',b'from other import post\npost()\n',1),
            ('model.py',b'class B:\r\n    pass\r\n',1),
            ('main.py',b'def syntax(',1),
            ('main.py',b'from copy import post\npost()\n',1)]:
        for folder in (a,b):
            p=folder/name
            if value is None:
                p.unlink()
            else:
                p.write_bytes(value)
        assert compare(a,b)['parsed']==count


def test_same_time_and_size(tmp_path):
    root=setup(tmp_path/'p')
    follow.once(root)
    p=root/'lib.py'
    st=p.stat()
    p.write_bytes(p.read_bytes().replace(b'1',b'2'))
    os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
    assert follow.once(root)['cache']['parsed']==1
    assert follow.preview(root)['source']['working_preview']


def test_corrupt_facts(tmp_path):
    root=setup(tmp_path/'p')
    follow.once(root)
    p=root/fact_cache.STORE/'a.json'
    p.write_bytes(b'{}')
    (root/'lib.py').write_bytes(b'pass')
    assert follow.once(root)['cache']['parsed']==3


def test_config_invalidates(tmp_path):
    root=setup(tmp_path/'p')
    follow.once(root)
    (root/'.projectmap/config.yaml').write_bytes(b'ignore: [model.py]\n')
    result=follow.once(root)
    assert result['cache']['parsed']==2 and result['cache']['reused']==0
    assert 'model.py' not in (root/result['graph']).read_text('utf8')


@pytest.mark.parametrize('which',['map.html','state.json'])
def test_failed_switch(tmp_path,monkeypatch,which):
    root=setup(tmp_path/'p')
    old=follow.once(root)
    state=root/follow.HOME/'state.json'
    paths=[state,root/old['graph'],root/old['html']]
    saved=list(map(sha,paths))
    p=root/'lib.py'
    raw=p.read_bytes()
    p.write_bytes(b'pass')
    orig=follow.atomic_text
    def fail(path,data):
        if path.name==which:
            raise OSError('interrupted')
        orig(path,data)
    monkeypatch.setattr(follow,'atomic_text',fail)
    with pytest.raises(OSError):
        follow.once(root)
    assert saved==list(map(sha,paths))
    with pytest.raises(ValueError):
        follow.preview(root)
    p.write_bytes(raw)
    assert not follow.once(root)['rebuilt']


def test_git_candidates_and_ignored(tmp_path):
    root=setup(tmp_path/'repo')
    def git(*args):
        subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
    git('init','-q')
    (root/'.gitignore').write_text('.projectmap/\nignore.py\n')
    git('add','--','main.py','model.py','lib.py','.gitignore')
    git('-c','user.name=Test','-c','user.email=test@example.invalid','-c','commit.gpgsign=false','commit','-qm','test')
    follow.once(root)
    (root/'lib.py').write_bytes(b'pass')
    git('add','--','lib.py')
    (root/'model.py').rename(root/'new.py')
    (root/'main.py').write_bytes(b'pass')
    (root/'ignore.py').write_bytes(b'pass')
    assert fact_cache.git_paths(root)=={'lib.py','model.py','new.py','main.py'}
    info=follow.once(root)['cache']
    assert info['parsed']==info['git_candidates']==3


def test_mixed_and_branch(tmp_path):
    a,b=(setup(tmp_path/n) for n in ('a','b'))
    for p in (a,b):
        (p/'view.html').write_bytes(b'<button id="submit" onclick="send()">OK</button>')
        (p/'flow.js').write_bytes(b'function send(){return fetch("/test");}')
        (p/'mod.bsl').write_text('Процедура Печать() Экспорт\nКонецПроцедуры\n','utf8')
        (p/'branch.py').write_bytes(b'def fn(x):\n    if x:\n        from lib import post\n        return post()\n')
    compare(a,b)
    for p in (a,b):
        (p/'lib.py').write_bytes(b'def post(): return 42\n')
    assert compare(a,b)['reused']>=4
