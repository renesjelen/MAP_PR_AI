"""A lifetime-only controls. Generated fixtures are synthetic and never execute project code."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
from unittest.mock import patch
import pytest
from projectmap import fact_cache as C, primary_update as P, freshness as V, following as F, view
from projectmap.dependencies import KEY


def make_cache(root,store=C.STORE):
    c=C.FactCache(root,{'files':{},'metadata':{}},{},store=store)
    c.dependencies={'reason':'control'}
    return c


def encoded(c):
    return json.dumps([c.key,c.new,c.pending],ensure_ascii=False,separators=(',',':')).encode()


def test_release_only_detaches_top_level_and_keeps_shared_bytes(tmp_path):
    c=make_cache(tmp_path)
    raw=json.dumps({'text':'кириллица😀\\quoted"'},ensure_ascii=False)
    stamp=['py','sha','text',None]; rows=[['shared',1]]
    old={'x.py':[stamp,raw]}; obs={'adapter:x.py':[stamp,rows],KEY:[{}, {}, {}]}; texts={'x.py':'source text'}
    c.old=old;c.observations=obs;c.texts=texts;c.new={'x.py':old['x.py']};c.pending={'adapter:x.py':obs['adapter:x.py'],KEY:obs[KEY]}
    expected=encoded(c);keep_new=c.new;keep_pending=c.pending;deps=c.dependencies;key=c.key;inputs=c.inputs
    c.release_build_inputs()
    assert c.old=={} and c.observations=={} and c.texts=={}
    assert old['x.py'][1]==raw and obs['adapter:x.py'][1] is rows and texts['x.py']=='source text'
    assert c.new is keep_new and c.pending is keep_pending and c.dependencies is deps and c.key is key and c.inputs is inputs
    assert c.new['x.py'] is old['x.py'] and c.pending['adapter:x.py'] is obs['adapter:x.py'] and encoded(c)==expected
    assert c.save('a')==hashlib.sha256(expected).hexdigest()
    assert (tmp_path/C.STORE/'a.json').read_bytes()==expected


@pytest.mark.parametrize('delta',[-1,0,1])
def test_exact_64mib_encoded_boundary(tmp_path,delta):
    # True 64MiB bound (not reduced mock). Unicode/escaping contributes to encoded length.
    c=make_cache(tmp_path); c.new={'x.py':[['py','sha','text',None],'кириллица😀\\"']}
    base=len(encoded(c));target=C.LIMIT+delta
    c.new['x.py'][1]+='a'*(target-base)
    raw=encoded(c);assert len(raw)==target
    path=tmp_path/C.STORE/'b.json';path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'old-inactive')
    c.release_build_inputs();got=c.save('b')
    if delta<=0:
        assert got==hashlib.sha256(raw).hexdigest() and path.read_bytes()==raw
    else:
        assert got is None and path.read_bytes()==b'old-inactive'


@pytest.mark.parametrize('still_over',[False,True])
def test_dependency_key_overflow_behavior_retained(tmp_path,monkeypatch,still_over):
    c=make_cache(tmp_path);c.new={'x.py':[['py','sha','text',None],'x'* (300 if still_over else 6)]};c.pending={KEY:[{}, {'x':'z'*300},{}]};old=c.pending[KEY];limit=len(encoded(c))-len(json.dumps(old).encode())+10 if not still_over else 32
    if not still_over:
        # Derive exact smaller payload size, retaining original KEY before save.
        original=c.pending;c.pending={};limit=len(encoded(c));c.pending=original
    monkeypatch.setattr(C,'LIMIT',limit)
    path=tmp_path/C.STORE/'b.json';path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'old-inactive');c.release_build_inputs();got=c.save('b')
    assert KEY not in c.pending and c.dependencies['reason']=='cache_limit'
    if still_over:assert got is None and path.read_bytes()==b'old-inactive'
    else:assert got==hashlib.sha256(encoded(c)).hexdigest() and path.read_bytes()==encoded(c)


def fixture(root):
    root.mkdir();(root/'one.py').write_text('def work(): return 1\n','utf8');(root/'client.py').write_text('from one import work\ndef run(): return work()\n','utf8');(root/'.projectmap').mkdir();(root/'.projectmap/config.yaml').write_text('ignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n','utf8')


def normalize(g):
    g=dict(g);g.pop('built_at');g['source']=dict(g['source']);g['source'].pop('seconds');return g


def test_release_boundary_and_working_render_is_pure(tmp_path,capsys):
    root=tmp_path/'app';fixture(root);events=[];orig_release=C.FactCache.release_build_inputs;orig_save=C.FactCache.save;orig_view=view.build_view
    def release(c):
        assert c.texts and c.new  # builder and adapters actually consumed files
        events.append('release');orig_release(c)
    def save(c,slot):
        assert not c.texts and not c.old and not c.observations and c.new
        events.append('save');return orig_save(c,slot)
    def checked_view(g,**kw):
        before=json.dumps(g,ensure_ascii=False,separators=(',',':'));v=orig_view(g,**kw)
        assert json.dumps(g,ensure_ascii=False,separators=(',',':'))==before
        events.append('render');return v
    with patch.object(C.FactCache,'release_build_inputs',release),patch.object(C.FactCache,'save',save),patch.object(view,'build_view',checked_view):
        assert V.update(root)==0;assert V.verify(root)['ok'];capsys.readouterr();first=F.once(root);assert first['status']=='current'
        (root/'one.py').write_text('def work(): return 2\n','utf8');warm=F.once(root);assert warm['status']=='current'
        graph=normalize(json.loads((root/warm['graph']).read_bytes()));full=F.once(root,full=True);assert normalize(json.loads((root/full['graph']).read_bytes()))==graph
    assert events.count('release')==events.count('save')>=3 and 'render' in events


@pytest.mark.parametrize('point',['graph.json','map.html','cache','state.json'])
def test_working_hard_kill_inactive_pointer(tmp_path,point,capsys):
    # For state.json kill BEFORE commit; for graph/html/cache kill AFTER inactive output write.
    root=tmp_path/'app';fixture(root);assert V.update(root)==0;capsys.readouterr();first=F.once(root);assert first['status']=='current'
    state=root/F.HOME/'state.json';prior=state.read_bytes();active={n:(root/first[n]).read_bytes() for n in ('graph','html')}
    (root/'one.py').write_text('def work(): return 2\n','utf8')
    code='import sys,os;sys.path[:0]='+repr([str(x) for x in sys.path if x])+"""
from pathlib import Path
from projectmap import following as F,fact_cache as C
root=Path(sys.argv[1]);point=sys.argv[2];orig=F.atomic_text;orig_save=C.FactCache.save
def write(path,text):
    if path.name==point=='state.json':os._exit(73)
    orig(path,text)
    if path.name==point:os._exit(73)
def save(self,slot):
    result=orig_save(self,slot);os._exit(73)
if point=='cache':C.FactCache.save=save
else:F.atomic_text=write
F.once(root)
"""
    env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(root.parent),PYTHONDONTWRITEBYTECODE='1');proc=subprocess.run([sys.executable,'-B','-X','utf8','-c',code,str(root),point],env=env,capture_output=True,timeout=60)
    assert proc.returncode==73,(point,proc.stdout,proc.stderr)
    assert state.read_bytes()==prior
    for n,raw in active.items():assert (root/first[n]).read_bytes()==raw
    with pytest.raises(ValueError):F.preview(root)
    rebuilt=F.once(root);assert rebuilt['status']=='current'
    warm=normalize(json.loads((root/rebuilt['graph']).read_bytes()));full=F.once(root,full=True);assert normalize(json.loads((root/full['graph']).read_bytes()))==warm