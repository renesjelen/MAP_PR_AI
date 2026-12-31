"""Public malformed config errors never expose parser source, including same client."""
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import pytest
from projectmap.freshness import update,verify
from projectmap.config import load_config,load_config_public
from projectmap.mcp_server import Graph

TOOL=Path(__file__).resolve().parents[1]
SECRET='PRIVATE_YAML_MARKER_903'
GOOD='title: healthy fixture\n'
BAD='title: [".projectmap/private-sessions/'+SECRET+'" bad]\n'
NAMES=('verify_map','quality','project_health','agent_start')
def fixture(root):
    (root/'service.py').write_text('def value(): return 42\n','utf8')
    cfg=root/'.projectmap/config.yaml';cfg.parent.mkdir();cfg.write_text(GOOD,'utf8')
    assert update(root)==0 and verify(root)['ok']
    return cfg

def command(root,*args):
    return [sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),*args,'--root',str(root)]

def test_same_long_lived_mcp_malformed_and_repaired_config(tmp_path):
    p=tmp_path;cfg=fixture(p)
    proc=subprocess.Popen(command(p,'mcp','--no-models'),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf8',text=True)
    q=queue.Queue();stderr=[]
    threading.Thread(target=lambda: [q.put(line) for line in proc.stdout],daemon=True).start()
    t=threading.Thread(target=lambda: stderr.extend(proc.stderr.readlines()),daemon=True);t.start()
    results={}
    try:
        for i,stage in enumerate(('before','malformed','repaired')):
            if stage=='malformed':cfg.write_text(BAD,'utf8')
            elif stage=='repaired':cfg.write_text(GOOD,'utf8')
            rows=[]
            for j,name in enumerate(NAMES):
                packet=dict(id=i*len(NAMES)+j+1,jsonrpc='2.0',method='tools/call',params=dict(name=name,arguments={}))
                proc.stdin.write(json.dumps(packet)+'\n');proc.stdin.flush()
                raw=q.get(timeout=30)
                assert SECRET not in raw,raw
                rows.append(json.loads(raw)['result'])
            results[stage]=rows
        proc.stdin.close();proc.wait(timeout=30);t.join(timeout=3)
    finally:
        if proc.poll() is None:proc.kill();proc.wait(timeout=10)
    assert proc.returncode==0
    assert all(not x['isError'] for stage in ('before','repaired') for x in results[stage])
    assert all(x['isError'] for x in results['malformed'])
    assert all('configuration invalid' in x['content'][0]['text'] for x in results['malformed'])
    assert SECRET not in ''.join(stderr) and verify(p)['ok']

def test_public_direct_cli_secret_free_and_owner_diagnostic_preserved(tmp_path):
    p=tmp_path;cfg=fixture(p);cfg.write_text(BAD,'utf8')
    for name in NAMES:
        pub=subprocess.run(command(p,'call',name,'--no-models'),capture_output=True,encoding='utf8',text=True,timeout=40)
        assert pub.returncode!=0 and SECRET not in pub.stdout+pub.stderr,(name,pub.stdout,pub.stderr)
        assert 'configuration invalid' in pub.stdout+pub.stderr
    owner=subprocess.run(command(p,'verify'),capture_output=True,encoding='utf8',text=True,timeout=40)
    assert owner.returncode!=0 and SECRET in owner.stdout+owner.stderr
    cfg.write_text(GOOD,'utf8')
    direct=subprocess.run(command(p,'call','verify_map','--no-models'),capture_output=True,encoding='utf8',text=True,timeout=40)
    assert direct.returncode==0 and json.loads(direct.stdout)['ok']

def test_parser_failure_during_public_handler_is_sanitized_even_if_repaired(tmp_path):
    p=tmp_path;cfg=fixture(p);g=Graph(p,p/'.projectmap/out/graph.json')
    def callback(graph,args):
        cfg.write_text(BAD,'utf8')
        try:load_config(p)
        finally:cfg.write_text(GOOD,'utf8')
    with pytest.raises(ValueError,match='configuration invalid') as e:
        g.guarded(callback,{})
    assert SECRET not in str(e.value) and verify(p)['ok']

def test_invalid_config_shape_fails_closed_public_loader(tmp_path):
    cfg=tmp_path/'.projectmap/config.yaml';cfg.parent.mkdir()
    cfg.write_text('["'+SECRET+'"]\n','utf8')
    with pytest.raises(ValueError,match='configuration invalid') as e:
        load_config_public(tmp_path)
    assert SECRET not in str(e.value)


def test_public_loader_rejects_reparse_before_read(tmp_path,monkeypatch):
    from projectmap import config
    root=tmp_path/'root';root.mkdir()
    target=tmp_path/'outside.yaml';target.write_text('title: private fixture', 'utf8')
    cfg=root/'.projectmap/config.yaml';cfg.parent.mkdir()
    try:
        cfg.symlink_to(target)
    except OSError:
        # Windows without symlink privileges: prove pre-read ordering with
        # an exact simulated path resolution result instead.
        real_resolve=Path.resolve
        monkeypatch.setattr(Path,'resolve',lambda p,*a,**kw: real_resolve(target,*a,**kw) if p==cfg else real_resolve(p,*a,**kw))
    def forbidden(*args,**kwargs):
        pytest.fail('A public config reparse target must not be read')
    monkeypatch.setattr(config,'load_config',forbidden)
    with pytest.raises(ValueError,match='configuration invalid'):
        load_config_public(root)
