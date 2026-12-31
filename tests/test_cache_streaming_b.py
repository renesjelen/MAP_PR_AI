"""Streaming cache controls, exact stdlib bytes and actual isolated recovery."""
import hashlib,json,math,os,subprocess,sys
from pathlib import Path
from unittest.mock import patch
import pytest
from projectmap import fact_cache as C, primary_update as P, freshness as V, following as F
from projectmap.dependencies import KEY


def expected(value):return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf8')
def path_for(root,slot='a'):return root/C.STORE/(slot+'.json')
def cache(root):
 c=C.FactCache(root,{'files':{},'metadata':{}},{});c.dependencies={'reason':'control'};return c


@pytest.mark.parametrize('value',[['кириллица😀','slash\\quote"\n\r\t\x00',True,None,1],{'order':[1,2],2:'int',False:'bool',None:'null',1.25:'float','nan':float('nan'),'inf':float('inf'),'negative':-float('inf'),'negative_zero':-0.0},[('tuple',3),{'nested':{'x':[1,2]}}],['界😀\\"\n'*200000]])
def test_exact_stdlib_bytes_generic(tmp_path,value):
 raw=expected(value);got,over=C._stream_cache(tmp_path,C.STORE+'a.json',value,len(raw));assert not over and got==hashlib.sha256(raw).hexdigest();assert path_for(tmp_path).read_bytes()==raw


@pytest.mark.parametrize('delta',[-1,0,1])
def test_real_64mib_byte_boundary(tmp_path,delta):
 value=['кириллица😀\\"'];base=len(expected(value));target=C.LIMIT+delta;value[0]+='a'*(target-base);raw=expected(value);assert len(raw)==target
 p=path_for(tmp_path);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'old-inactive');got,over=C._stream_cache(tmp_path,C.STORE+'a.json',value,C.LIMIT)
 if delta<=0:assert not over and got==hashlib.sha256(raw).hexdigest() and p.read_bytes()==raw
 else:assert over and got is None and p.read_bytes()==b'old-inactive'
 assert sorted(x.name for x in p.parent.iterdir())==['a.json']


@pytest.mark.parametrize('kind',['drop_success','drop_still_over','no_key','key_none','invalid_tail'])
def test_overflow_fallback_semantics(tmp_path,monkeypatch,kind):
 c=cache(tmp_path);c.new={'x.py':[['py','sha','text',None],'a'*200]};c.pending={KEY:[{}, {'x':'z'*300},{}]}
 if kind=='no_key':c.pending={'other':'z'*300}
 if kind=='key_none':c.pending={KEY:None};c.new['x.py'][1]+='z'*300
 if kind=='invalid_tail':c.pending={KEY:['z'*300,object()]}
 limit=len(expected([c.key,c.new,{}])) if kind=='drop_success' else 32;monkeypatch.setattr(C,'LIMIT',limit)
 p=path_for(tmp_path);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'old-inactive');got=c.save('a')
 if kind=='drop_success':
  raw=expected([c.key,c.new,c.pending]);assert got==hashlib.sha256(raw).hexdigest() and p.read_bytes()==raw and c.dependencies['reason']=='cache_limit' and KEY not in c.pending
 else:
  assert got is None and p.read_bytes()==b'old-inactive'
  if kind=='drop_still_over':assert c.dependencies['reason']=='cache_limit' and KEY not in c.pending
  else:assert c.dependencies['reason']=='control'
  if kind=='invalid_tail':assert KEY in c.pending  # old encoder fails before KEY pop, even if prior prefix over cap
  if kind=='key_none':assert KEY not in c.pending  # original pop(None) removes without retry
 assert sorted(x.name for x in p.parent.iterdir())==['a.json']


@pytest.mark.parametrize('kind',['unsupported','cycle','surrogate'])
def test_invalid_tail_preserves_no_publish(tmp_path,kind):
 c=cache(tmp_path);bad=[]
 if kind=='unsupported':bad=object()
 elif kind=='cycle':bad.append(bad)
 else:bad='\ud800'
 c.pending={KEY:['x'*200,bad]};p=path_for(tmp_path);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'old-inactive');assert c.save('a') is None and p.read_bytes()==b'old-inactive' and KEY in c.pending;assert sorted(x.name for x in p.parent.iterdir())==['a.json']


@pytest.mark.parametrize('point',['write','flush','fsync','replace'])
def test_stream_failure_cleanup(tmp_path,point,monkeypatch):
 c=cache(tmp_path);c.new={'x.py':[['py','sha','text',None],'x'*200000]};p=path_for(tmp_path);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'old-inactive');orig=C.tempfile.NamedTemporaryFile
 class Wrapper:
  def __init__(self,out):self.out=out
  def __getattr__(self,n):return getattr(self.out,n)
  def write(self,data):
   if point=='write':raise OSError('synthetic write failure')
   return self.out.write(data)
  def flush(self):
   if point=='flush':raise OSError('synthetic flush failure')
   return self.out.flush()
 def fail(*args,**kwargs):raise OSError('synthetic '+point+' failure')
 if point in ('write','flush'):monkeypatch.setattr(C.tempfile,'NamedTemporaryFile',lambda *a,**kw:Wrapper(orig(*a,**kw)))
 elif point=='fsync':monkeypatch.setattr(C.os,'fsync',fail)
 else:monkeypatch.setattr(C.os,'replace',fail)
 assert c.save('a') is None and p.read_bytes()==b'old-inactive';assert sorted(x.name for x in p.parent.iterdir())==['a.json']


def fixture(root):
 root.mkdir();(root/'one.py').write_text('def work(): return 1\n','utf8');(root/'client.py').write_text('from one import work\ndef run(): return work()\n','utf8');(root/'.projectmap').mkdir();(root/'.projectmap/config.yaml').write_text('ignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n','utf8')

def normalize(g):
 g=dict(g);g.pop('built_at');g['source']=dict(g['source']);g['source'].pop('seconds');return g

@pytest.mark.parametrize('scope',['primary','working'])
@pytest.mark.parametrize('point',['mid_temp','before_replace','after_replace'])
def test_actual_hard_kill_stream_cache_recovery(tmp_path,scope,point,capsys):
 root=tmp_path/'app';fixture(root);assert V.update(root)==0;capsys.readouterr();cfg=P.load_config(root)
 if scope=='primary':state=root/P.STATE;prior=state.read_bytes();data=json.loads(prior);active={root/cfg.graph:(root/cfg.graph).read_bytes(),root/C.PRIMARY_STORE/(data['slot']+'.json'):(root/C.PRIMARY_STORE/(data['slot']+'.json')).read_bytes()}
 else:
  result=F.once(root);assert result['status']=='current';state=root/F.HOME/'state.json';prior=state.read_bytes();data=json.loads(prior);active={root/result['graph']:(root/result['graph']).read_bytes(),root/result['html']:(root/result['html']).read_bytes(),root/C.STORE/(data['slot']+'.json'):(root/C.STORE/(data['slot']+'.json')).read_bytes()}
 store=root/(C.PRIMARY_STORE if scope=='primary' else C.STORE);preexisting={f.name for f in store.iterdir() if f.is_file()}
 if scope=='primary':assert 'writer.lock' in preexisting
 pre_lock={f.name:f.read_bytes() for f in store.iterdir() if f.is_file() and f.name.endswith('.lock')}
 (root/'one.py').write_text('def work(): return 2\n','utf8')
 code='import sys,os;sys.path[:0]='+repr([str(x) for x in sys.path if x])+"""
from pathlib import Path
from projectmap import fact_cache as C, primary_update as P, following as F
root=Path(sys.argv[1]);scope=sys.argv[2];point=sys.argv[3];target='primary-facts' if scope=='primary' else 'facts';orig=C.tempfile.NamedTemporaryFile;orig_replace=C.os.replace
class Wrap:
 def __init__(self,out):self.out=out
 def __getattr__(self,n):return getattr(self.out,n)
 def write(self,data):
  n=self.out.write(data);self.out.flush();os._exit(73)
def temp(*a,**kw):
 out=orig(*a,**kw)
 return Wrap(out) if Path(kw.get('dir','')).name==target else out
def replace(src,dest):
 p=Path(dest);matched=p.parent.name==target and p.name in ('a.json','b.json')
 if matched and point=='before_replace':os._exit(73)
 orig_replace(src,dest)
 if matched:os._exit(73)
if point=='mid_temp':C.tempfile.NamedTemporaryFile=temp
else:C.os.replace=replace
if scope=='primary':P.update(root)
else:F.once(root)
"""
 env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(root.parent),PYTHONDONTWRITEBYTECODE='1');proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(root),scope,point],env=env,capture_output=True,timeout=60);assert proc.returncode==73,(scope,point,proc.stdout,proc.stderr)
 assert state.read_bytes()==prior
 temps=[f for f in store.iterdir() if f.is_file() and f.name not in preexisting and f.name not in ('a.json','b.json','state.json')]
 if scope=='primary':assert (store/'writer.lock').read_bytes()==pre_lock['writer.lock']
 if point in ('mid_temp','before_replace'):assert len(temps)==1 and all(f.name not in prior.decode('utf8') and 0<f.stat().st_size<=C.LIMIT for f in temps)
 else:assert not temps
 for f,raw in active.items():assert f.read_bytes()==raw
 if scope=='primary':
  assert P.pending(root) and not V.verify(root)['ok'];assert V.update(root)==0;capsys.readouterr();assert not P.pending(root) and V.verify(root)['ok'];warm=normalize(json.loads((root/cfg.graph).read_bytes()));assert V.update(root,full=True)==0;capsys.readouterr();assert normalize(json.loads((root/cfg.graph).read_bytes()))==warm
 else:
  with pytest.raises(ValueError):F.preview(root)
  retry=F.once(root);assert retry['status']=='current' and not P.pending(root);warm=normalize(json.loads((root/retry['graph']).read_bytes()));full=F.once(root,full=True);assert normalize(json.loads((root/full['graph']).read_bytes()))==warm
 # Hard-kill temp can remain private/unreferenced (same as historical atomic_text); never pointer to temp.
 assert json.loads(state.read_bytes())['slot'] in ('a','b')