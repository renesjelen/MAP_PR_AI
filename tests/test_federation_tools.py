"""MCP integration tests; no project execution or access outside test roots."""
import hashlib
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from projectmap import mcp_server as M

def write(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(text,'utf8');return path

def save(path,data):return write(path,json.dumps(data,ensure_ascii=False))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def bridge(root):
    kit=Path(M.__file__).resolve().parents[1]
    command=[sys.executable,'-B','-X','utf8',str(kit/'map.py'),'mcp','--root',str(root)]
    return subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf8')
def ask(proc,name,args):
    request={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':args}}
    proc.stdin.write(json.dumps(request)+'\n');proc.stdin.flush()
    reply=json.loads(proc.stdout.readline())
    assert not reply.get('error'),reply
    result=reply['result'];assert not result['isError'],result
    return json.loads(result['content'][0]['text'])

def test_mcp_federation_scope_revocation(tmp_path):
    root=tmp_path/'coordinator';root.mkdir()
    client=tmp_path/'client';svc=tmp_path/'service';lib=tmp_path/'library'
    write(client/'client.py','from api import submit\ndef call(): return submit(5)\ndef test_call(): return call()\n')
    write(svc/'api.py','def submit(x): return x\n')
    write(lib/'api.py','def submit(x): return x+1\n')
    manifest={'projects':{'client':{'root':str(client),'imports':{'api':'service'}},'service':{'root':str(svc)},'library':{'root':str(lib)}}}
    save(root/'.projectmap/federation.json',manifest)
    scope=root/'.projectmap/federation-scope.json'
    save(scope,{'generation':1,'allow':['client','service','library']})
    proc=bridge(root)
    try:
        first=ask(proc,'federation_map',{'operation':'build'})
        assert first['ok'] and len(first['map']['projects'])==3
        assert any(e['from']['symbol']=='call' and e['to']['project_id']=='service' for e in first['map']['edges'])
        write(svc/'api.py','def submit(x,y): return x+y\n')
        changed=ask(proc,'federation_map',{'operation':'build'})
        assert changed['map']['incompatible'] and changed['map']['incompatible'][0]['dependent_tests']
        save(scope,{'generation':2,'allow':['client','library']})
        hidden=ask(proc,'federation_map',{'operation':'build'})
        assert 'service' not in json.dumps(hidden)
        assert not ask(proc,'federation_map',{'operation':'read','receipt':changed['receipt']})['ok']
        assert ask(proc,'federation_map',{'operation':'summary'})['project_count']==2
        save(scope,{'generation':3,'allow':['client','service','library']})
        restored=ask(proc,'federation_map',{'operation':'build'})
        assert restored['ok'] and restored['map']==changed['map']
        # The coordinator is not silently indexed.
        assert not (root/'.projectmap/out/graph.json').exists()
    finally:
        proc.stdin.close();proc.wait(timeout=20);assert proc.returncode==0,proc.stderr.read()

def test_mcp_port_compare_scoped_observations(tmp_path):
    root=tmp_path/'coordinator';root.mkdir()
    base=root/'.projectmap/port-observations';base.mkdir(parents=True)
    seed=base/'seed.sqlite'
    with sqlite3.connect(seed) as db:db.execute('create table t(x integer)')
    inp=save(base/'input.json',{'seed_db':'seed.sqlite','seed_db_sha256':sha(seed)})
    plan=save(base/'plan.json',{'steps':[['case','write']],'input':'input.json','input_sha256':sha(inp)})
    b1=write(base/'left-build.py','# pinned reference')
    b2=write(base/'right-build.py','# pinned candidate')
    def obs(build,value):
        return {'plan_sha256':sha(plan),'input_sha256':sha(inp),'initial_db_sha256':sha(seed),
                'build':build.name,'build_sha256':sha(build),'steps':[{'case':'case','step':'write',
                'observed':{'http':[200],'rows':[[value]],'relations':[],'files':{},'side_effects':1}}]}
    save(base/'left.json',obs(b1,1));save(base/'right.json',obs(b2,2))
    proc=bridge(root)
    try:
        r=ask(proc,'port_compare_observations',{'plan':'plan.json','left':'left.json','right':'right.json'})
        assert not r['ok'] and r['first_divergence']['step']=='write' and r['observations_only']
        r=ask(proc,'port_compare_observations',{'plan':'../outside.json','left':'left.json','right':'right.json'})
        assert r=={'ok':False,'error':'not available'}
        assert not (root/'.projectmap/out/graph.json').exists()
    finally:
        proc.stdin.close();proc.wait(timeout=20);assert proc.returncode==0,proc.stderr.read()


def test_federation_scope_local_shadow_and_snapshot(tmp_path,monkeypatch):
    from projectmap import federation as f
    root=tmp_path/'coordinator';root.mkdir();client=tmp_path/'client';svc=tmp_path/'service'
    write(client/'client.py','from api import submit\ndef safe(): return submit(5)\ndef shadow(submit): return submit(5)\n')
    write(client/'private.py','def PRIVATE_FEDERATION_MARKER(): return 1\n')
    write(client/'.projectmap/config.yaml','ignore: [".projectmap/**","private.py"]\n')
    api=write(svc/'api.py','def submit(x): return x\n')
    manifest=save(root/'manifest.json',{'projects':{'client':{'root':str(client),'imports':{'api':'service'}},'service':{'root':str(svc)}}})
    scope=save(root/'scope.json',{'generation':1,'allow':['client','service']})
    obj=f.Federation(manifest,scope);first=obj.dispatch({'operation':'build'})
    assert first['ok'] and 'PRIVATE_FEDERATION_MARKER' not in json.dumps(first)
    assert any(e['from']['symbol']=='safe' for e in first['map']['edges'])
    assert not any(e['from']['symbol']=='shadow' for e in first['map']['edges'])
    original=f.sha;done=False
    def mutate(path):
        nonlocal done
        if path==api and not done:
            done=True;write(api,'def submit(x): return x+1\n')
        return original(path)
    monkeypatch.setattr(f,'sha',mutate)
    assert obj.dispatch({'operation':'build'})=={'ok':False,'error':'not available'}
    assert done


def test_federation_rejects_junction_and_duplicate_revoked_root(tmp_path):
    import os
    import pytest
    from projectmap.federation import Federation
    root=tmp_path/'coordinator';root.mkdir();hidden=tmp_path/'hidden';hidden.mkdir()
    write(hidden/'api.py','def PRIVATE_JUNCTION_CANARY(): return 42\n')
    alias=tmp_path/'alias'
    if os.name=='nt':
        env=dict(os.environ,PROJECTMAP_TEST_JUNCTION=str(alias),PROJECTMAP_TEST_TARGET=str(hidden))
        subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command','New-Item -ItemType Junction -Path $env:PROJECTMAP_TEST_JUNCTION -Target $env:PROJECTMAP_TEST_TARGET | Out-Null'],env=env,check=True,capture_output=True,timeout=20)
    else:alias.symlink_to(hidden,target_is_directory=True)
    manifest=save(root/'manifest.json',{'projects':{'alias':{'root':str(alias)},'hidden':{'root':str(hidden)}}})
    scope=save(root/'scope.json',{'generation':1,'allow':['alias']});f=Federation(manifest,scope)
    assert f.dispatch({'operation':'build'})=={'ok':False,'error':'not available'}
    save(manifest,{'projects':{'alias':{'root':str(hidden)},'hidden':{'root':str(hidden)}}})
    assert f.dispatch({'operation':'build'})=={'ok':False,'error':'not available'}
