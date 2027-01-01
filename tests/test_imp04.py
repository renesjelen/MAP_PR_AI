"""IMP-04 acceptance regressions on synthetic, isolated roots only."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from projectmap import following as F, fact_cache
from projectmap.config import load_config
from projectmap.continuity import inputs
from projectmap.freshness import digest_or_none
from projectmap import mcp_server as M

def write(root, name, text):
    p=root/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(text.encode())
    return p

def read(p):
    return json.loads(p.read_bytes())

def pin(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def graph(root, reply):
    value=read(root/reply['graph'])
    value.pop('built_at')
    value['source'].pop('seconds')
    return [value,reply['processes'],reply['behavior'],reply['change_summary']]

def check(root, other=None):
    reply=F.once(root)
    expected=F.once(other or root,full=True)
    assert graph(root,reply)==graph(other or root,expected)
    return reply

@pytest.fixture
def app(tmp_path):
    p=tmp_path/'app'
    p.mkdir()
    write(p,'main.py','from lib import work\nwork()\n')
    write(p,'lib.py','def work(): return 1\n')
    write(p,'closed_secret_path.py','def IMP04_PRIVATE_MARKER_891(): return 3\n')
    return p

def previous(root,reply):
    state=root/F.HOME/'state.json'
    names=[state,root/reply['graph'],root/reply['html'],root/fact_cache.STORE/(read(state)['slot']+'.json')]
    return names,[pin(p) for p in names]

def assert_last(root, paths, before):
    assert [pin(p) for p in paths]==before
    cfg=load_config(root)
    now=inputs(root,cfg)
    assert F.current(root,now,digest_or_none(root/cfg.graph))['status']=='stale'
    with pytest.raises(ValueError):
        F.preview(root)

@pytest.mark.parametrize('point',['graph.json','map.html','cache','state.json'])
def test_interrupted_generation(app,point):
    reply=F.once(app)
    paths,before=previous(app,reply)
    write(app,'lib.py','def work(): return 2\n')
    # BaseException models a process abort, not an ordinary cache write error
    # (ordinary disk/cache faults intentionally fall back to a graph without cache).
    class SimulatedAbort(BaseException):pass
    original=F.atomic_text
    def fail(dest,text):
        if dest.name==point:raise SimulatedAbort(point)
        return original(dest,text)
    def cache_fail(root,rel,value,limit):
        raise SimulatedAbort(point)
    with pytest.raises(SimulatedAbort):
        if point=='cache':
            with patch.object(fact_cache,'_stream_cache',cache_fail):F.once(app)
        else:
            with patch.object(F,'atomic_text',fail):F.once(app)
    assert_last(app,paths,before)
    check(app)

def test_disappears_during_read(app):
    reply=F.once(app)
    paths,before=previous(app,reply)
    write(app,'lib.py','def work(): return 2\n')
    original=fact_cache.FactCache.read
    def vanish(self,path):
        if path=='lib.py':(app/path).unlink()
        return original(self,path)
    with patch.object(fact_cache.FactCache,'read',vanish):
        with pytest.raises(FileNotFoundError):F.once(app)
    assert_last(app,paths,before)
    write(app,'lib.py','def work(): return 2\n')
    check(app)

@pytest.mark.parametrize('damage',['invalid','oversize'])
def test_cache_damage_and_bound(app,damage):
    reply=F.once(app)
    state=read(app/F.HOME/'state.json')
    cached=app/fact_cache.STORE/(state['slot']+'.json')
    if damage=='invalid':
        cached.write_bytes(b'{"truncated":')
    else:
        with cached.open('r+b') as out:out.truncate(64*1024*1024+1)
        assert cached.stat().st_size>fact_cache.LIMIT
    write(app,'lib.py','def work(): return 7\n')
    result=F.once(app)
    assert result['cache']['dependencies']['reason']=='cold_or_invalid'
    assert result['cache']['parsed']>0
    active=app/fact_cache.STORE/(read(app/F.HOME/'state.json')['slot']+'.json')
    assert active.stat().st_size<=64*1024*1024
    expected=F.once(app,full=True)
    assert graph(app,result)==graph(app,expected)

def test_cache_limit_refuses_save_and_recovers(app):
    with patch.object(fact_cache,'LIMIT',128):
        r=F.once(app)
        assert not r['cache']['stored']
        assert read(app/F.HOME/'state.json')['facts'] is None
    write(app,'lib.py','def work(): return 6\n')
    result=F.once(app)
    assert result['cache']['parsed']>0 and result['cache']['stored']
    expected=F.once(app,full=True)
    assert graph(app,result)==graph(app,expected)

def test_exclusive_other_process(app):
    F.once(app)
    code='import sys;from pathlib import Path;sys.path[:0]='+repr([str(x) for x in sys.path if x])+"""
from projectmap.following import once
try: once(Path(sys.argv[1]))
except ValueError: sys.exit(0)
sys.exit(2)
"""
    with F.exclusive(app):
        r=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(app)],capture_output=True,timeout=30)
        assert r.returncode==0,(r.stdout,r.stderr)
    check(app)

def test_git_branch_staged_untracked_and_same_mtime(tmp_path):
    a=tmp_path/'warm'/'app';b=tmp_path/'full'/'app';a.mkdir(parents=True)
    def git(repo,*args):
        return subprocess.check_output(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','-c','core.autocrlf=false','-c','core.hooksPath='+str(tmp_path/'nohooks'),*args],stderr=subprocess.PIPE,timeout=20)
    write(a,'.gitignore','.projectmap/\n')
    write(a,'main.py','from lib import work\nwork()\n')
    write(a,'lib.py','def work(): return 1\n')
    git(a,'init','-b','primary');git(a,'add','.');git(a,'commit','-m','base')
    git(a,'switch','-c','alternate');write(a,'lib.py','def work(): return 2\n');git(a,'commit','-am','alternate')
    git(a,'switch','primary');shutil.copytree(a,b)
    check(a,b)
    for p in (a,b):git(p,'switch','alternate')
    check(a,b)
    for p in (a,b):
        f=p/'lib.py';st=f.stat();write(p,'lib.py','def work(): return 3\n');os.utime(f,ns=(st.st_atime_ns,st.st_mtime_ns));assert f.stat().st_size==st.st_size
    check(a,b)
    for p in (a,b):git(p,'add','lib.py');write(p,'new.py','from lib import work\nwork()\n')
    check(a,b)
    for p in (a,b):git(p,'mv','lib.py','Lib.py')
    check(a,b)
    for p in (a,b):(p/'new.py').unlink()
    check(a,b)

def test_configuration_and_grammar_input(app,monkeypatch,tmp_path):
    supplied=Path(os.environ.get('PROJECTMAP_GRAMMARS') or (Path(M.__file__).resolve().parents[1]/'assets/grammars'))
    dlls=list(supplied.rglob('*tree_sitter_javascript.*'))
    assert dlls,'real packaged grammar required'
    # Use the actual native library cache layout, never a flattened decoy. An
    # isolated worker releases Windows DLL handles before the mutation.
    grammar=tmp_path/'grammars'
    shutil.copytree(supplied,grammar)
    env=dict(os.environ,PROJECTMAP_GRAMMARS=str(grammar),PROJECTMAP_OFFLINE='1',PROJECTMAP_NO_MODELS='1')
    kit=Path(M.__file__).resolve().parents[1]
    code="import sys,json;from pathlib import Path;from projectmap.following import once;print(json.dumps(once(Path(sys.argv[1]),full=sys.argv[2]=='full'),ensure_ascii=False))"
    def isolated(full=False):
        proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(app),'full' if full else 'warm'],cwd=kit,env=env,capture_output=True,encoding='utf8',timeout=90)
        assert proc.returncode==0,(proc.stdout,proc.stderr)
        return json.loads(proc.stdout.strip().splitlines()[-1])
    write(app,'ui.js','function start(){return 1;}\nstart();\n')
    initial=isolated()
    assert initial['cache']['parsed']>=1
    assert any(n['kind']=='symbol' and n.get('path')=='ui.js' and n.get('label')=='start' for n in graph(app,initial)[0]['nodes'])
    target=grammar/dlls[0].relative_to(supplied)
    with target.open('ab') as out:out.write(b'IMP04 grammar revision marker')
    write(app,'lib.py','def work(): return 4\n')
    r=isolated()
    assert r['cache']['parsed']>=2  # edited Python and unchanged JS with changed grammar pin
    full=isolated(full=True)
    assert graph(app,r)==graph(app,full)
    write(app,'.projectmap/config.yaml','ignore: [".projectmap/**", "closed_secret_path.py"]\n')
    r=isolated()
    assert r['cache']['dependencies']['reason']=='cold_or_invalid'
    active=app/fact_cache.STORE/(read(app/F.HOME/'state.json')['slot']+'.json')
    for p in [active,app/r['graph'],app/r['html'],app/F.HOME/'state.json']:
        assert b'IMP04_PRIVATE_MARKER_891' not in p.read_bytes() and b'closed_secret_path.py' not in p.read_bytes()
    full=isolated(full=True)
    assert graph(app,r)==graph(app,full)

def rpc(g,name,query):
    return M.handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':{'query':query}}},g)

def test_old_session_and_direct_query_after_access_narrowing(app):
    from projectmap.freshness import update
    assert update(app)==0
    cfg=load_config(app)
    old=M.Graph(app,app/cfg.graph)
    hidden='IMP04_PRIVATE_MARKER_891'
    query=[('search',hidden),('file','closed_secret_path.py'),('get_symbol_source',hidden)]
    initial=[json.dumps(rpc(old,n,q),ensure_ascii=False) for n,q in query]
    assert hidden in initial[0] and 'closed_secret_path.py' in initial[1]
    write(app,'.projectmap/config.yaml','ignore: [".projectmap/**", "closed_secret_path.py"]\n')
    # Same living Graph / MCP session, no reload by operator, BEFORE update.
    after=[json.dumps(rpc(old,n,q),ensure_ascii=False) for n,q in query]
    assert all(hidden not in x and 'closed_secret_path.py' not in x for x in after),after
    assert update(app)==0
    after=[json.dumps(rpc(old,n,q),ensure_ascii=False) for n,q in query]
    assert all(hidden not in x and 'closed_secret_path.py' not in x for x in after),after


def test_live_stdio_and_preview_revocation(app):
    from projectmap.freshness import update
    assert update(app)==0
    F.once(app)
    kit=Path(M.__file__).resolve().parents[1]
    command=[sys.executable,'-B','-X','utf8',str(kit/'map.py')]
    proc=subprocess.Popen(command+['mcp','--root',str(app)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf8')
    marker='IMP04_PRIVATE_MARKER_891'; hidden='closed_secret_path.py'
    def ask(name,query):
        msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':{'query':query}}}
        proc.stdin.write(json.dumps(msg)+'\n');proc.stdin.flush()
        return proc.stdout.readline()
    try:
        assert marker in ask('search',marker)
        write(app,'.projectmap/config.yaml','ignore: [".projectmap/**", "closed_secret_path.py"]\n')
        for n,q in [('search',marker),('file',hidden),('get_symbol_source',marker)]:
            reply=ask(n,q)
            assert reply and marker not in reply and hidden not in reply,reply
        direct=subprocess.run(command+['call','get_symbol_source','--root',str(app),'--query',marker],capture_output=True,encoding='utf8',timeout=30)
        assert direct.returncode and marker not in direct.stdout+direct.stderr and hidden not in direct.stdout+direct.stderr
        stale_export=app/'.projectmap/out/denied.html'
        export=subprocess.run(command+['core','export','--root',str(app),'--output',str(stale_export)],capture_output=True,encoding='utf8',timeout=30)
        assert export.returncode and not stale_export.exists() and marker not in export.stdout+export.stderr and hidden not in export.stdout+export.stderr
        r=F.once(app)
        active=app/fact_cache.STORE/(read(app/F.HOME/'state.json')['slot']+'.json')
        for target in [active,app/r['graph'],app/r['html'],app/F.HOME/'state.json']:
            assert marker.encode() not in target.read_bytes() and hidden.encode() not in target.read_bytes(), str(target.name)
        assert marker not in json.dumps(r) and hidden not in json.dumps(r)
        assert update(app)==0
        for n,q in [('search',marker),('file',hidden),('get_symbol_source',marker)]:
            reply=ask(n,q)
            assert reply and marker not in reply and hidden not in reply,reply
    finally:
        proc.stdin.close()
        proc.wait(timeout=20)
        assert proc.returncode==0,proc.stderr.read()
