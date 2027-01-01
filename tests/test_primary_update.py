"""Primary update tests; project input files are never executed."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
import pytest

from projectmap import freshness as V, following as F, mcp_server as M
from projectmap import primary_update as P
from projectmap.fact_cache import FactCache,PRIMARY_STORE
from projectmap.resolve import Resolver

def w(root,name,text):
    p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,'utf8');return p

def graph(root):
    cfg=P.load_config(root);value=json.loads((root/cfg.graph).read_bytes())
    value.pop('built_at');value['source'].pop('seconds')
    return value

def result(capsys):
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])

@pytest.fixture
def pair(tmp_path):
    a=tmp_path/'warm'/'app';b=tmp_path/'full'/'app'
    for p in (a,b):
        for name,text in {'one.py':'def post(): return 101\n','two.py':'def post(): return 202\n',
                          'three.py':'def post(): return 303\n','facade_a.py':'from one import post\n',
                          'facade_b.py':'from two import post\n','client_a.py':'from facade_a import post\ndef run(): return post()\n',
                          'client_b.py':'from facade_b import post\ndef run(): return post()\n'}.items():w(p,name,text)
        w(p,'.projectmap/config.yaml','ignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n')
    return a,b

def compare(a,b,capsys):
    assert V.update(a)==0;warm=result(capsys)
    assert V.update(b,full=True)==0;full=result(capsys)
    assert warm['ok'] and full['ok'] and graph(a)==graph(b)
    assert V.verify(a)['ok'] and V.verify(b)['ok']
    return warm,full

def test_main_update_warm_full_real_resolution(pair,capsys):
    a,b=pair;compare(a,b,capsys)
    for provider in ('three','one'):
        for p in (a,b):w(p,'facade_a.py',f'from {provider} import post\n')
        calls=[];original=Resolver.resolve_call
        def count(self,call):
            calls.append(call.path)
            return original(self,call)
        with patch.object(Resolver,'resolve_call',count):
            assert V.update(a)==0
        warm=result(capsys)
        assert calls.count('client_a.py')==1 and calls.count('client_b.py')==0,calls
        assert warm['cache']['dependencies']['reused_calls']>=1
        assert V.update(b,full=True)==0
        assert result(capsys)['cache']['mode']=='full'
        assert graph(a)==graph(b)
    state=json.loads((a/P.STATE).read_bytes())
    assert state['facts'] and (a/PRIMARY_STORE/(state['slot']+'.json')).is_file()
    assert not (a/F.HOME/'state.json').exists()
    assert V.update(a)==0
    assert result(capsys)['cache']['mode']=='unchanged'

def test_main_update_all_edit_classes(pair,capsys):
    a,b=pair;compare(a,b,capsys)
    edits=[('one.py','def post(): return 777\n'),('one.py','def post(): return 777\ndef extra(): return 1\n'),
           ('facade_a.py','from three import post\n'),('two.py',None)]
    for name,value in edits:
        for p in (a,b):
            if value is None:(p/name).unlink()
            else:w(p,name,value)
        compare(a,b,capsys)

@pytest.mark.parametrize('point',['graph.json','PROJECT-MAP.md','map.html','knowledge-atlas.md','verified.json','state.json','cache'])
def test_primary_hard_kill_and_recover(tmp_path,point,capsys):
    root=tmp_path/'app'
    w(root,'main.py','from lib import work\nwork()\n');w(root,'lib.py','def work(): return 1\n')
    assert V.update(root)==0;result(capsys)
    md=root/'docs/PROJECT-MAP.md'
    md.write_text('Ручное описание: сохранить при откате.\n'+md.read_text('utf8'),'utf8')
    assert V.update(root)==0;result(capsys)
    w(root,'lib.py','def work(): return 2\n');w(root,'added.py','def added(): return 42\n')
    code='import sys,os;sys.path[:0]='+repr([str(x) for x in sys.path if x])+"""
from pathlib import Path
from projectmap import primary_update as P, fact_cache
root=Path(sys.argv[1]);point=sys.argv[2]
original=P.Publication.write
def fail(self,path,text):
    original(self,path,text)
    if path.name==point: os._exit(73)
original_save=fact_cache.FactCache.save
def fail_cache(self,slot):
    value=original_save(self,slot)
    os._exit(73)
if point=='cache':fact_cache.FactCache.save=fail_cache
else:P.Publication.write=fail
P.update(root)
"""
    proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(root),point],capture_output=True,timeout=60)
    assert proc.returncode==73,(point,proc.stdout,proc.stderr)
    assert P.pending(root) and not V.verify(root)['ok']
    cfg=P.load_config(root)
    g=M.Graph(root,root/cfg.graph,lazy=True)
    reply=M.handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'search','arguments':{'query':'added'}}},g)
    assert reply['result']['isError']
    with pytest.raises(ValueError):F.once(root)
    assert V.update(root)==0
    assert result(capsys)['ok'] and not P.pending(root) and V.verify(root)['ok']
    assert md.read_text('utf8').startswith('Ручное описание: сохранить при откате.')
    warm=graph(root)
    assert V.update(root,full=True)==0;result(capsys)
    assert graph(root)==warm

def test_primary_cache_is_independent_and_recovers_damage(pair,capsys):
    a,b=pair;compare(a,b,capsys)
    preview=F.once(a)
    observer=(a/F.HOME/'state.json').read_bytes()
    primary=json.loads((a/P.STATE).read_bytes())
    active=a/PRIMARY_STORE/(primary['slot']+'.json')
    with active.open('r+b') as out:out.truncate(64*1024*1024+1)
    for p in (a,b):w(p,'one.py','def post(): return 888\n')
    warm,_=compare(a,b,capsys)
    assert warm['cache']['dependencies']['reason']=='cold_or_invalid'
    assert (a/F.HOME/'state.json').read_bytes()==observer
    assert (a/PRIMARY_STORE/(json.loads((a/P.STATE).read_bytes())['slot']+'.json')).stat().st_size<=64*1024*1024

def test_primary_revokes_old_scope(tmp_path,capsys):
    root=tmp_path/'app'
    w(root,'public.py','def allowed(): return 1\n');w(root,'secret.py','def PRIMARY_SECRET_IX17(): return 7\n')
    assert V.update(root)==0;result(capsys)
    old=M.Graph(root,root/P.load_config(root).graph)
    w(root,'.projectmap/config.yaml','ignore: [".projectmap/**","secret.py"]\n')
    msg={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'get_symbol_source','arguments':{'query':'PRIMARY_SECRET_IX17'}}}
    before=json.dumps(M.handle(msg,old))
    assert 'PRIMARY_SECRET_IX17' not in before and 'secret.py' not in before
    assert V.update(root)==0;result(capsys)
    after=json.dumps(M.handle(msg,old))
    assert 'PRIMARY_SECRET_IX17' not in after and 'secret.py' not in after
    state=json.loads((root/P.STATE).read_bytes())
    for path in [root/PRIMARY_STORE/(state['slot']+'.json'),root/P.load_config(root).graph,root/V.HTML,root/V.ATLAS,root/P.STATE]:
        assert b'PRIMARY_SECRET_IX17' not in path.read_bytes() and b'secret.py' not in path.read_bytes(),path
    assert V.verify(root)['ok']

def test_primary_writer_exclusion(pair,capsys):
    a,b=pair;compare(a,b,capsys)
    with F.exclusive(a,lock_path=P.LOCK):
        with pytest.raises(ValueError):V.update(a)
    compare(a,b,capsys)


PRIMARY_IMPORT_CASES=(
    'test_independent_reexports_use_saved_b','test_missing_module_add_delete','test_same_name_fallback_only',
    'test_alias_shadow_and_import_line','test_base_class_change','test_package_init_relative_cycle',
    'test_guard_added_and_removed','test_case_change_in_path','test_unknown_parse_safe_fallback')

@pytest.mark.parametrize('case',PRIMARY_IMPORT_CASES)
def test_primary_import_cases(case,tmp_path,monkeypatch):
    import io,contextlib
    import test_pm20import as original_cases
    from projectmap import python_calls
    def step(tmp,edits,mp):
        seen=[];imports=[];paths=[]
        original=Resolver.resolve_call;orig_edges=Resolver.import_edges;orig_mod=python_calls.module_path
        def trace(self,c):seen.append(c.path);return original(self,c)
        def edge(self,p):imports.append(p);return orig_edges(self,p)
        def mod(p,m,f):x=orig_mod(p,m,f);paths.append((p,m,x));return x
        with mp.context() as context:
            context.setattr(Resolver,'resolve_call',trace);context.setattr(Resolver,'import_edges',edge);context.setattr(python_calls,'module_path',mod)
            rows=[];graphs=[]
            for mode in ('warm','full'):
                root=tmp/mode/'app';root.mkdir(parents=True,exist_ok=True)
                if not (root/'.projectmap/config.yaml').exists():w(root,'.projectmap/config.yaml','ignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n')
                for name,text in edits.items():
                    if text is None:(root/name).unlink()
                    else:w(root,name,text)
                seen.clear();imports.clear();paths.clear()
                output=io.StringIO()
                with contextlib.redirect_stdout(output):assert V.update(root,full=mode=='full')==0
                r=json.loads(output.getvalue().strip().splitlines()[-1]);graphs.append(graph(root))
                rows.append((list(seen),list(imports),list(paths),r['cache']))
            assert graphs[0]==graphs[1]
            return graphs[0],rows[0],rows[1]
    monkeypatch.setattr(original_cases,'step',step)
    getattr(original_cases,case)(tmp_path,monkeypatch)

def test_primary_git_snapshot_history_and_mtime(tmp_path,capsys):
    a=tmp_path/'warm'/'app';b=tmp_path/'full'/'app';a.mkdir(parents=True)
    def git(repo,*args):
        return subprocess.check_output(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','-c','core.autocrlf=false','-c','core.hooksPath='+str(tmp_path/'nohooks'),*args],stderr=subprocess.PIPE,timeout=20)
    w(a,'.gitignore','.projectmap/\n');w(a,'main.py','from lib import work\nwork()\n');w(a,'lib.py','def work(): return 1\n')
    git(a,'init','-b','primary');git(a,'add','.');git(a,'commit','-m','base');git(a,'switch','-c','alternate');w(a,'lib.py','def work(): return 2\n');git(a,'commit','-am','alternate');git(a,'switch','primary');shutil.copytree(a,b)
    compare(a,b,capsys)
    for p in (a,b):git(p,'switch','alternate')
    compare(a,b,capsys)
    assert graph(a)['source']['git_head'] and any(n['kind']=='commit' for n in graph(a)['nodes'])
    for p in (a,b):
        f=p/'lib.py';st=f.stat();w(p,'lib.py','def work(): return 3\n');os.utime(f,ns=(st.st_atime_ns,st.st_mtime_ns));assert f.stat().st_size==st.st_size
    compare(a,b,capsys)
    for p in (a,b):git(p,'add','lib.py');w(p,'new.py','from lib import work\nwork()\n')
    compare(a,b,capsys)
    for p in (a,b):git(p,'mv','lib.py','Lib.py')
    compare(a,b,capsys)
    for p in (a,b):(p/'new.py').unlink()
    compare(a,b,capsys)

def test_primary_disappearing_input_and_two_processes(pair,capsys):
    a,b=pair;compare(a,b,capsys)
    w(a,'one.py','def post(): return 809\n')
    old=(a/P.load_config(a).graph).read_bytes();receipt=(a/V.RECEIPT).read_bytes()
    original=FactCache.read
    def vanish(self,path):
        if path=='one.py':(a/path).unlink()
        return original(self,path)
    with patch.object(FactCache,'read',vanish):
        with pytest.raises(FileNotFoundError):V.update(a)
    assert not P.pending(a) and (a/P.load_config(a).graph).read_bytes()==old and (a/V.RECEIPT).read_bytes()==receipt
    w(a,'one.py','def post(): return 809\n');w(b,'one.py','def post(): return 809\n')
    code='import sys;sys.path[:0]='+repr([str(x) for x in sys.path if x])+"\nfrom pathlib import Path\nfrom projectmap.freshness import update\ntry: update(Path(sys.argv[1]))\nexcept ValueError: sys.exit(0)\nsys.exit(2)"
    with F.exclusive(a,lock_path=P.LOCK):
        second=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(a)],capture_output=True,timeout=30)
        assert second.returncode==0,(second.stdout,second.stderr)
    compare(a,b,capsys)

def test_primary_corrupt_cache_and_grammar(pair,capsys,monkeypatch,tmp_path):
    a,b=pair
    supplied=Path(os.environ.get('PROJECTMAP_GRAMMARS') or (Path(M.__file__).resolve().parents[1]/'assets/grammars'));dlls=list(supplied.rglob('*tree_sitter_javascript.*'));assert dlls
    # A flat DLL is not a cache for tree-sitter-language-pack. Retain the
    # entire pinned layout; execute builds in distinct processes because
    # Windows locks a DLL loaded into the current process. The mutation below
    # is thus applied to the actual parser binary, not a decoy flat file.
    grammar=tmp_path/'grammars';shutil.copytree(supplied,grammar)
    env=dict(os.environ,PROJECTMAP_GRAMMARS=str(grammar),PROJECTMAP_NO_MODELS='1')
    code='import sys;sys.path[:0]='+repr([str(x) for x in sys.path if x])+";from pathlib import Path;from projectmap.freshness import update;raise SystemExit(update(Path(sys.argv[1]),full=sys.argv[2]=='full'))"
    def compare_fresh():
        rows=[]
        for root,mode in ((a,'warm'),(b,'full')):
            proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(root),mode],env=env,capture_output=True,encoding='utf8',timeout=90)
            assert proc.returncode==0,(proc.stdout,proc.stderr)
            row=json.loads(proc.stdout.strip().splitlines()[-1]);assert row['ok'];rows.append(row)
        assert graph(a)==graph(b)
        assert any(n['kind']=='symbol' and n.get('path')=='ui.js' and n.get('label')=='start' for n in graph(a)['nodes'])
        with monkeypatch.context() as mp:
            mp.setenv('PROJECTMAP_GRAMMARS',str(grammar))
            assert V.verify(a)['ok'] and V.verify(b)['ok']
        return rows
    for p in (a,b):w(p,'ui.js','function start(){return 1;}\nstart();\n')
    compare_fresh()
    with (grammar/dlls[0].relative_to(supplied)).open('ab') as out:out.write(b'primary gram revision marker')
    for p in (a,b):w(p,'one.py','def post(): return 809\n')
    warm,_=compare_fresh();assert warm['cache']['parsed']>=2
    active=a/PRIMARY_STORE/(json.loads((a/P.STATE).read_bytes())['slot']+'.json');active.write_bytes(b'bad cache')
    for p in (a,b):w(p,'one.py','def post(): return 810\n')
    warm,_=compare_fresh();assert warm['cache']['dependencies']['reason']=='cold_or_invalid'


def test_primary_release_profile_and_scope_revocation(tmp_path,capsys):
    import hashlib
    root=tmp_path/'app';public=w(root,'public.py','def allowed(): return 1\n');private=w(root,'secret.py','def PRIMARY_PROFILE_SECRET_91(): return 3\n')
    pins={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (public,private)}
    model={'schema':1,'active':'current','profiles':{'current':{'version':'one','pins':pins}}}
    w(root,'.projectmap/release.json',json.dumps(model));assert V.update(root)==0;result(capsys)
    kit=Path(M.__file__).resolve().parents[1];cmd=[sys.executable,'-B','-X','utf8',str(kit/'map.py')]
    proc=subprocess.Popen(cmd+['mcp','--root',str(root)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding='utf8')
    marker='PRIMARY_PROFILE_SECRET_91'
    def ask():
        data={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'get_symbol_source','arguments':{'query':marker,'profile':'current'}}}
        proc.stdin.write(json.dumps(data)+'\n');proc.stdin.flush();return proc.stdout.readline()
    try:
        assert marker in ask()
        model['profiles']['current']['version']='two';del pins['secret.py'];w(root,'.projectmap/release.json',json.dumps(model))
        w(root,'.projectmap/config.yaml','ignore: [".projectmap/**","secret.py"]\n')
        message=ask();assert message and marker not in message and 'secret.py' not in message
        assert V.update(root)==0;result(capsys)
        message=ask();assert message and marker not in message and 'secret.py' not in message
        assert V.verify(root)['profiles']==['current']
        active=root/PRIMARY_STORE/(json.loads((root/P.STATE).read_bytes())['slot']+'.json')
        for p in (active,root/V.HTML,root/P.load_config(root).graph):
            assert marker.encode() not in p.read_bytes() and b'secret.py' not in p.read_bytes(),p
    finally:
        proc.stdin.close();proc.wait(timeout=20);assert proc.returncode==0,proc.stderr.read()
