"""Synthetic external authority changes at real stream write and replace, plus crash."""
import json,os,subprocess,sys
from pathlib import Path
import pytest
from projectmap import fact_cache as fc,freshness as V,primary_update as P
from projectmap.config import DEFAULT_GRAPH
from projectmap.mcp_server import Graph,handle
from projectmap.coverage_ledger import sha
from test_coverage_ledger import initialize,write,git
DENIED='internal/old_feature.py'; ALLOWED='app/allowed.py'; MARKER='DENIED_MIDSTREAM_SCOPE_SENTINEL_73C1'
OWNER='import pathlib,os,sys; p=pathlib.Path(sys.argv[1]); t=p.with_name("release.external.tmp"); t.write_bytes(pathlib.Path(sys.argv[2]).read_bytes()); os.replace(t,p)'
def setup(tmp_path):
    root=tmp_path/'work';initialize(root)
    write(root,ALLOWED,''.join(f'def permitted_{i:04d}():\n    return {i}\n' for i in range(1200)).encode())
    write(root,DENIED,('def '+MARKER+'():\n    return 17\n').encode());git(root,'add','.');git(root,'commit','-m','wide')
    pins={p:sha((root/p).read_bytes()) for p in (ALLOWED,DENIED)}
    model={'schema':1,'active':'wide','profiles':{'wide':{'version':'one','pins':pins},'limited':{'version':'two','pins':{ALLOWED:pins[ALLOWED]}}}}
    release=write(root,'.projectmap/release.json',json.dumps(model).encode());assert V.update(root)==0
    model['active']='limited';narrow=write(tmp_path,'narrow.json',json.dumps(model).encode());g=Graph(root,root/DEFAULT_GRAPH)
    old={sha(p.read_bytes()) for p in [root/DEFAULT_GRAPH,*list((root/fc.PRIMARY_STORE).glob('*.json'))]};assert len(old)>=2
    git(root,'commit','--allow-empty','-m','same tree');return root,release,narrow,g,old,pins

def query(g):
    return handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'impact','arguments':{'query':ALLOWED,'runtime_evidence':True}}},g)['result']

def refused(g):
    rep=query(g); assert rep['isError'] and DENIED not in json.dumps(rep) and MARKER not in json.dumps(rep)

def no_active(root):
    for p in [root/DEFAULT_GRAPH,root/V.RECEIPT,root/V.HTML,root/V.ATLAS,root/'docs/PROJECT-MAP.md',root/P.STATE,*list((root/fc.PRIMARY_STORE).glob('*.json')),*list((root/fc.PRIMARY_STORE).glob('tmp*'))]:
        if p.is_file(): assert DENIED.encode() not in p.read_bytes() and MARKER.encode() not in p.read_bytes(),str(p)

def final_check(root,g,old,pins):
    assert V.update(root)==0 and V.verify(root)['ok'];no_active(root)
    for view in (g,Graph(root,root/DEFAULT_GRAPH)):
        rep=query(view);assert not rep['isError'] and ALLOWED in json.dumps(rep) and DENIED not in json.dumps(rep)
    found={sha(p.read_bytes()) for p in (root/P.QUARANTINE).rglob('*') if p.is_file()};assert old<=found
    assert {p:sha((root/p).read_bytes()) for p in pins}==pins

@pytest.mark.parametrize('point',['write','replace_after_guard'])
def test_scope_switch_during_real_stream(tmp_path,monkeypatch,point):
    root,release,narrow,g,old,pins=setup(tmp_path);actual=fc._stream_cache;writes=[];switched=[]
    def switch():
        assert not switched;subprocess.run([sys.executable,'-B','-c',OWNER,str(release),str(narrow)],check=True);switched.append(True)
        refused(g);refused(Graph(root,root/DEFAULT_GRAPH,lazy=True))
    def stream(*args,**kwargs):
        factory=fc.tempfile.NamedTemporaryFile;real_replace=fc.os.replace
        class Writer:
            def __init__(self,out):self.out=out
            def __getattr__(self,key):return getattr(self.out,key)
            def write(self,b):
                n=self.out.write(b);writes.append(n)
                if point=='write' and not switched:assert n>=fc._BUFFER;switch()
                return n
        def replace(src,dst):
            if point=='replace_after_guard' and not switched and Path(dst).parent==root/fc.PRIMARY_STORE:
                switch()
            return real_replace(src,dst)
        with monkeypatch.context() as mp:
            mp.setattr(fc.tempfile,'NamedTemporaryFile',lambda *a,**k:Writer(factory(*a,**k)))
            mp.setattr(fc.os,'replace',replace)
            return actual(*args,**kwargs)
    with monkeypatch.context() as mp:
        mp.setattr(fc,'_stream_cache',stream)
        with pytest.raises(ValueError,match='Project changed'):V.update(root)
    assert switched and len(writes)>=2;refused(g);refused(Graph(root,root/DEFAULT_GRAPH,lazy=True));no_active(root)
    assert not list((root/fc.PRIMARY_STORE).glob('*.json')) and not list((root/fc.PRIMARY_STORE).glob('tmp*'))
    final_check(root,g,old,pins)


def test_hard_kill_after_external_switch_mid_stream(tmp_path):
    root,release,narrow,g,old,pins=setup(tmp_path)
    code=r'''
import os,sys,subprocess
from pathlib import Path
from projectmap import fact_cache as fc,freshness as V
root,release,narrow=map(Path,sys.argv[1:4]);owner=sys.argv[4];actual=fc._stream_cache
def stream(*args,**kwargs):
 factory=fc.tempfile.NamedTemporaryFile
 class Writer:
  def __init__(self,out):self.out=out
  def __getattr__(self,key):return getattr(self.out,key)
  def write(self,b):
   n=self.out.write(b);assert n>=fc._BUFFER;self.out.flush();os.fsync(self.out.fileno())
   subprocess.run([sys.executable,'-B','-c',owner,str(release),str(narrow)],check=True);os._exit(73)
 fc.tempfile.NamedTemporaryFile=lambda *a,**k:Writer(factory(*a,**k))
 return actual(*args,**kwargs)
fc._stream_cache=stream;V.update(root);raise AssertionError('not killed')
'''
    p=subprocess.run([sys.executable,'-B','-c',code,str(root),str(release),str(narrow),OWNER],capture_output=True,timeout=120)
    write(tmp_path,'crash.stdout',p.stdout);write(tmp_path,'crash.stderr',p.stderr);write(tmp_path,'crash.exit',str(p.returncode).encode());assert p.returncode==73
    assert (root/V.PRIMARY_PENDING).exists();refused(g);refused(Graph(root,root/DEFAULT_GRAPH,lazy=True))
    temps=list((root/fc.PRIMARY_STORE).glob(fc.CACHE_TEMP_PREFIX+'*'));assert temps;temp_hashes={sha(p.read_bytes()) for p in temps}
    final_check(root,g,old|temp_hashes,pins);assert not list((root/fc.PRIMARY_STORE).glob('tmp*'))


def change_during_write(monkeypatch, root, owner):
    actual=fc._stream_cache; events=[]
    def stream(*args,**kwargs):
        factory=fc.tempfile.NamedTemporaryFile
        class Writer:
            def __init__(self,out):self.out=out
            def __getattr__(self,key):return getattr(self.out,key)
            def write(self,b):
                n=self.out.write(b)
                if not events:
                    assert n>=fc._BUFFER;owner();events.append(n)
                return n
        with monkeypatch.context() as mp:
            mp.setattr(fc.tempfile,'NamedTemporaryFile',lambda *a,**k:Writer(factory(*a,**k)))
            return actual(*args,**kwargs)
    monkeypatch.setattr(fc,'_stream_cache',stream)
    return events

@pytest.mark.parametrize('change',['invalid','removed'])
def test_invalid_or_removed_authority_before_recover(tmp_path,monkeypatch,change):
    root,release,narrow,g,old,pins=setup(tmp_path)
    note=write(root,fc.PRIMARY_STORE+'owner-note.txt',b'unrelated private owner bytes'); before=sha(note.read_bytes())
    action='import sys,pathlib,os; p=pathlib.Path(sys.argv[1]); p.unlink()' if change=='removed' else 'import sys,pathlib,os; p=pathlib.Path(sys.argv[1]); t=p.with_name("invalid.scope.tmp"); t.write_bytes(b"not-json"); os.replace(t,p)'
    def owner():
        subprocess.run([sys.executable,'-B','-c',action,str(release)],check=True)
        refused(g);refused(Graph(root,root/DEFAULT_GRAPH,lazy=True))
    with monkeypatch.context() as mp:
        events=change_during_write(mp,root,owner)
        with pytest.raises(ValueError):V.update(root)
    assert events;no_active(root);assert not (root/P.STATE).exists() and not list((root/fc.PRIMARY_STORE).glob('*.json')) and not list((root/fc.PRIMARY_STORE).glob('tmp*'))
    if change=='invalid':refused(g);refused(Graph(root,root/DEFAULT_GRAPH,lazy=True))
    # Removed profile deliberately means unscoped to the current product, so
    # no stale broad receipt before explicitly restoring authorized narrow.
    subprocess.run([sys.executable,'-B','-c',OWNER,str(release),str(narrow)],check=True)
    final_check(root,g,old,pins);assert sha(note.read_bytes())==before


def test_quarantine_io_failure_keeps_pending_retryable(tmp_path,monkeypatch):
    root,release,narrow,g,old,pins=setup(tmp_path)
    note=write(root,fc.PRIMARY_STORE+'owner-note.txt',b'unrelated private owner bytes');before=sha(note.read_bytes())
    real=P.quarantine_file; failed=[]
    def fault(root_arg,path):
        if not failed and path.parent==root/fc.PRIMARY_STORE and path.name in ('a.json','b.json') and path.is_file():
            failed.append(path.name);raise OSError('synthetic quarantine access failure')
        return real(root_arg,path)
    def owner():subprocess.run([sys.executable,'-B','-c',OWNER,str(release),str(narrow)],check=True)
    with monkeypatch.context() as mp:
        events=change_during_write(mp,root,owner);mp.setattr(P,'quarantine_file',fault)
        with pytest.raises(OSError,match='synthetic quarantine access failure'):V.update(root)
    assert events and failed and (root/V.PRIMARY_PENDING).exists();refused(g);refused(Graph(root,root/DEFAULT_GRAPH,lazy=True))
    final_check(root,g,old,pins);assert not (root/V.PRIMARY_PENDING).exists() and sha(note.read_bytes())==before
