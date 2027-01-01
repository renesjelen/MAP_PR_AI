"""Owner-initiated structural maintenance; public observations never write."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
import pytest
from projectmap import freshness as V,maintenance as M,primary_update as P


def files(root):
    return {p.relative_to(root).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob('*') if p.is_file()}


def cli(root,*args):
    kit=Path(P.__file__).resolve().parents[1]
    proc=subprocess.run([sys.executable,'-B','-X','utf8',str(kit/'map.py'),args[0],'--root',str(root),*args[1:]],capture_output=True,encoding='utf8',timeout=60)
    assert proc.returncode==0,(proc.stdout,proc.stderr)
    return json.loads(proc.stdout)


def project(tmp_path):
    root=tmp_path/'app';root.mkdir();(root/'a.py').write_text('def f(): return 1\n',encoding='utf8');return root


def test_read_only_then_explicit_apply(tmp_path,monkeypatch):
    root=project(tmp_path);monkeypatch.setenv('PROJECTMAP_NO_MODELS','1')
    original=files(root);result=cli(root,'maintain');assert result['structure']=='missing' and files(root)==original
    built=cli(root,'maintain','--apply');assert built['after']['structure']=='current' and built['applied']
    current=files(root);again=cli(root,'maintain','--apply');assert not again['applied'] and files(root)==current
    (root/'a.py').write_text('def f(): return 2\n',encoding='utf8');dirty=files(root)
    status=cli(root,'maintain');assert status['structure']=='stale' and status['next']=='maintain --apply' and files(root)==dirty
    changed=cli(root,'maintain','--apply');assert changed['after']['structure']=='current' and changed['publication']['cache']['parsed']>=1
    assert not (root/'.git').exists() and not (root/'.git/hooks').exists()


def test_entry_and_registered_review_same_read_only_status(tmp_path,monkeypatch):
    root=project(tmp_path);monkeypatch.setenv('PROJECTMAP_NO_MODELS','1');cli(root,'maintain','--apply')
    initial=files(root);entry=cli(root,'call','--no-models','agent_start');assert entry['maintenance']['structure']=='current' and files(root)==initial
    cli(root,'call','--no-models','task_prepare','--task','S1','--paths','a.py','--save')
    (root/'a.py').write_text('def f(): return 2\n',encoding='utf8');g=root/P.load_config(root).graph;old=g.read_bytes()
    stale=cli(root,'call','--no-models','agent_start');assert stale['maintenance']['structure']=='stale'
    review=cli(root,'call','--no-models','change_review','--task','S1','--paths','a.py','--save')
    assert review['maintenance']['structure']=='stale' and g.read_bytes()==old
    assert review['review_digest'];assert cli(root,'maintain','--apply')['after']['structure']=='current'


def test_configured_enrichment_partial_without_transport(tmp_path,monkeypatch):
    root=project(tmp_path);(root/'.projectmap').mkdir();(root/'.projectmap/config.yaml').write_text('ignore: [".projectmap/**"]\ndescriptions: {model: fake, paths: [auto]}\nmap: {files: [".projectmap/out/navigation.md"]}\n',encoding='utf8')
    from projectmap import descriptions
    def forbidden(*args,**kwargs):raise AssertionError('model transport must not run')
    monkeypatch.setattr(descriptions,'local',forbidden);monkeypatch.setenv('PROJECTMAP_NO_MODELS','1')
    r=M.run(root,apply=True);assert r['after']['structure']=='current' and r['after']['enrichment']['state']=='partial'
    assert r['after']['enrichment']['layers']['descriptions']['pending']==1 and r['after']['enrichment']['model_revision_verified'] is False
    current=files(root);assert not M.run(root,apply=True)['applied'] and files(root)==current
    with pytest.raises(ValueError):M.run(root,enrich=True,max_items=1)
    with pytest.raises(ValueError):M.run(root,apply=True,enrich=True,max_items=1)
    assert files(root)==current


def test_pending_and_scope_are_not_mislabeled(tmp_path,monkeypatch):
    root=project(tmp_path);monkeypatch.setenv('PROJECTMAP_NO_MODELS','1');M.run(root,apply=True)
    marker=V.local(root,V.PRIMARY_PENDING);marker.parent.mkdir(parents=True,exist_ok=True);marker.write_text('{}',encoding='utf8')
    original=files(root);assert M.report(root)['structure']=='pending' and files(root)==original
    marker.unlink()
    p=root/'a.py';pin=hashlib.sha256(p.read_bytes()).hexdigest()
    (root/'.projectmap/release.json').write_text(json.dumps({'schema':1,'active':'one','profiles':{'one':{'version':'one','pins':{'a.py':pin}}}}),encoding='utf8')
    assert M.run(root,apply=True)['after']['enrichment']['state']=='scope_disabled'
    original=files(root);assert M.report(root)['enrichment']['state']=='scope_disabled' and files(root)==original


def test_exact_queue_retains_only_current_fingerprints(tmp_path,monkeypatch):
    root=project(tmp_path);(root/'b.py').write_text('def independent(): return 9\n',encoding='utf8')
    (root/'.projectmap').mkdir();(root/'.projectmap/config.yaml').write_text('ignore: [".projectmap/**"]\ndescriptions: {model: fake, paths: [auto]}\nmap: {files: [".projectmap/out/navigation.md"]}\n',encoding='utf8')
    from projectmap import descriptions,enrichment
    monkeypatch.setenv('PROJECTMAP_NO_MODELS','1');M.run(root,apply=True)
    def request(route):assert route=='api/v1/models';return {'models':[{'size_bytes':1,'loaded_instances':[{'id':'fake'}]}]}
    def infer(*_):return '\u041e\u0431\u0440\u0430\u0431\u0430\u0442\u044b\u0432\u0430\u0435\u0442 \u0434\u0430\u043d\u043d\u044b\u0435.'
    _,g,_=enrichment.snapshot(root);assert descriptions.generate(g,'fake',['a.py','b.py'],request=request,infer=infer)==(2,2,2)
    cache=root/'.projectmap/out/descriptions.json';old=cache.read_bytes()
    assert M.report(root,exact=True)['enrichment']['layers']['descriptions']['pending']==0
    (root/'a.py').write_text('def f(): return 2\n',encoding='utf8')
    result=M.run(root,apply=True);assert cache.read_bytes()==old
    assert result['after']['enrichment']['layers']['descriptions']['pending']==1
    _,g,_=enrichment.snapshot(root)
    assert descriptions.generate(g,'fake',['a.py','b.py'],request=request,infer=infer,max_items=1,preserve_revision=True)==(2,2,1)
    a=json.loads(old)['items'];b=json.loads(cache.read_bytes())['items'];assert a['sym:b.py::independent']==b['sym:b.py::independent']
    assert M.report(root,exact=True)['enrichment']['layers']['descriptions']['pending']==0
