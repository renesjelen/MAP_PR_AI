# Open developer publication fences and real interrupted worker controls.
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from projectmap import primary_update as P
from projectmap import freshness as V
from projectmap.mcp_server import Graph,handle


def test_completed_writer_and_stale_recovery_cannot_resurrect(tmp_path):
    p=tmp_path/"x.json";p.write_text("old",encoding="utf8")
    a=P.Publication(tmp_path,[p]);a.write(p,"first");a.finish()
    with pytest.raises(ValueError):a.write(p,"delayed-old")
    assert not P.pending(tmp_path) and p.read_text()=="first"
    b=P.Publication(tmp_path,[p]);b.write(p,"second")
    marker=b.marker.read_bytes()
    with pytest.raises(ValueError):a.recover()
    with pytest.raises(ValueError):a.finish()
    assert b.marker.read_bytes()==marker and p.read_text()=="second"
    b.finish()
    assert not P.pending(tmp_path)


def test_legacy_marker_recovery_compatible(tmp_path):
    p=tmp_path/"x.json";p.write_text("new",encoding="utf8")
    old=b"old";old_sha=P._hash(old);new_sha=V.sha(p)
    backup=V.local(tmp_path,P.JOURNAL+"backup-0.bin");P._bytes(backup,old)
    marker=V.local(tmp_path,V.PRIMARY_PENDING)
    P._json(marker,P._sealed({"schema":1,"rows":{"x.json":{"old":old_sha,"now":new_sha,"known":[old_sha,new_sha],"backup":0}}}))
    tx=P.Publication.__new__(P.Publication);tx.root=tmp_path;tx.marker=marker;tx.outputs={"x.json":p}
    assert tx.recover()==0
    assert p.read_bytes()==old and not marker.exists() and not backup.exists()


def test_process_exit_mid_publication_and_rebuild(tmp_path):
    root=tmp_path/"app";root.mkdir()
    (root/"a.py").write_text("def f(): return 1\n",encoding="utf8")
    assert V.update(root)==0 and V.verify(root)["ok"]
    (root/"a.py").write_text("def f(): return 2\n",encoding="utf8")
    source=Path(__file__).resolve().parents[1]
    env=dict(os.environ,PROJECTMAP_NO_MODELS="1",PYTHONPATH=os.pathsep.join([str(source),os.environ.get("PYTHONPATH","")]))
    worker="""import os,sys
from pathlib import Path
from projectmap import primary_update as p
old=p.Publication.write
def interrupted(self,path,text):
    old(self,path,text)
    if path.name=='graph.json':
        os._exit(47)
p.Publication.write=interrupted
p.update(Path(sys.argv[1]))
"""
    child=subprocess.run([sys.executable,"-B","-c",worker,str(root)],env=env,capture_output=True,timeout=60)
    assert child.returncode==47,(child.stdout,child.stderr)
    assert P.pending(root) and not V.verify(root)["ok"]
    g=Graph(root,root/P.load_config(root).graph,lazy=True)
    response=handle({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search","arguments":{"query":"f"}}},g)
    assert response["result"]["isError"]
    assert V.update(root)==0 and V.verify(root)["ok"] and not P.pending(root)
    graph=json.loads((root/P.load_config(root).graph).read_bytes())
    assert V.update(root,full=True)==0
    full=json.loads((root/P.load_config(root).graph).read_bytes())
    # Build timestamps are intentionally volatile; compare every semantic field.
    graph.pop("built_at");full.pop("built_at")
    # The measured build duration is not a semantic field either.
    graph["source"].pop("seconds",None);full["source"].pop("seconds",None)
    assert graph==full


def test_failed_output_write_does_not_publish_partial_graph(tmp_path, monkeypatch):
    import errno
    root=tmp_path/'app';root.mkdir()
    source=root/'a.py';source.write_text('def f(): return 1\n',encoding='utf8')
    assert V.update(root)==0
    path=root/P.load_config(root).graph
    old=path.read_bytes();receipt=(root/V.RECEIPT).read_bytes()
    source.write_text('def f(): return 2\n',encoding='utf8')
    original=P._bytes;failed=[]
    def no_space(dest,data):
        if dest==path and not failed:
            failed.append(str(dest))
            raise OSError(errno.ENOSPC,'injected no space')
        return original(dest,data)
    with monkeypatch.context() as patch:
        patch.setattr(P,'_bytes',no_space)
        with pytest.raises(OSError) as exc:V.update(root)
        assert exc.value.errno==errno.ENOSPC and failed
    assert path.read_bytes()==old and (root/V.RECEIPT).read_bytes()==receipt
    assert not P.pending(root) and not V.verify(root)['ok']
    assert V.update(root)==0 and V.verify(root)['ok']


def test_rename_delete_readd_preserves_independent_facts(tmp_path,capsys):
    root=tmp_path/'app';root.mkdir()
    def w(name,body):(root/name).write_text(body,encoding='utf8')
    w('a.py','def f(): return 1\n');w('stable.py','def stable(): return 9\n')
    w('caller.py','from a import f\ndef use(): return f()\n')
    assert V.update(root)==0;capsys.readouterr()
    for phase in ('rename','delete','readd'):
        if phase=='rename':
            (root/'a.py').rename(root/'renamed.py');w('caller.py','from renamed import f\ndef use(): return f()\n')
        elif phase=='delete':(root/'renamed.py').unlink()
        else:w('renamed.py','def f(): return 3\n')
        assert V.update(root)==0
        stats=json.loads(capsys.readouterr().out.strip().splitlines()[-1])['cache']
        assert stats['reused']>=1,stats
        path=root/P.load_config(root).graph
        warm=json.loads(path.read_bytes())
        assert len({n['id'] for n in warm['nodes']})==len(warm['nodes'])
        assert V.update(root,full=True)==0;capsys.readouterr()
        full=json.loads(path.read_bytes())
        for g in (warm,full):g.pop('built_at');g['source'].pop('seconds',None)
        assert warm==full
