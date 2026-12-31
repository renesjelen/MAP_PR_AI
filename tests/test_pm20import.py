"""PM20IMPORT: external resolver trace and exact complete-graph oracle."""
import json
from projectmap.following import once
from projectmap.resolve import Resolver
from projectmap import python_calls


def step(tmp, edits, monkeypatch):
    seen=[];imports=[];paths=[]
    original=Resolver.resolve_call;orig_edges=Resolver.import_edges;orig_mod=python_calls.module_path
    def trace(self,c):seen.append(c.path);return original(self,c)
    def edge(self,p):imports.append(p);return orig_edges(self,p)
    def mod(p,m,f):x=orig_mod(p,m,f);paths.append((p,m,x));return x
    with monkeypatch.context() as mp:
        mp.setattr(Resolver,'resolve_call',trace);mp.setattr(Resolver,'import_edges',edge);mp.setattr(python_calls,'module_path',mod)
        rows=[];graphs=[]
        for mode in ('warm','full'):
            root=tmp/mode;root.mkdir(exist_ok=True)
            for name,text in edits.items():
                p=root/name
                if text is None:p.unlink()
                else:p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,'utf8')
            seen.clear();imports.clear();paths.clear();r=once(root,full=mode=='full')
            g=json.loads((root/r['graph']).read_bytes());del g['built_at'],g['source']['seconds'];graphs.append((g,r['behavior'],r['processes'],r['change_summary']))
            rows.append((list(seen),list(imports),list(paths),r['cache']))
        assert graphs[0]==graphs[1]
        return graphs[0][0],rows[0],rows[1]


def edges(g,source,rel='calls'):
    return [e for e in g['edges'] if e['rel']==rel and source in e['from']]


def test_independent_reexports_use_saved_b(tmp_path,monkeypatch):
    step(tmp_path,{'one.py':'def post(): return 101','two.py':'def post(): return 202','three.py':'def post(): return 303',
        'facade_a.py':'from one import post','facade_b.py':'from two import post',
        'client_a.py':'from facade_a import post\ndef run(): return post()', 'client_b.py':'from facade_b import post\ndef run(): return post()'},monkeypatch)
    for dest in ('three','one'):
        g,w,f=step(tmp_path,{'facade_a.py':'from '+dest+' import post'},monkeypatch)
        a=edges(g,'client_a.py')[0];b=edges(g,'client_b.py')[0]
        assert dest+'.py' in a['to'] and 'two.py' in b['to']
        assert a['sites'][0][2]==[['client_a.py',1],['facade_a.py',1]]
        assert w[0].count('client_a.py')==1 and 'client_b.py' not in w[0]
        assert 'client_b.py' not in w[1] and all(x[0]!='client_b.py' for x in w[2])
        assert 'client_b.py' in f[0] and w[3]['dependencies']['reused_calls']==1
        assert set(w[3]['dependencies']['dirty_reasons'])=={'facade_a.py','client_a.py'}


def test_missing_module_add_delete(tmp_path,monkeypatch):
    step(tmp_path,{'a.py':'from missing import run as alias\nalias()','b.py':'from two import run\nrun()','two.py':'def run(): pass'},monkeypatch)
    for body in ('def run(): pass',None):
        g,w,_=step(tmp_path,{'missing.py':body},monkeypatch);assert bool(edges(g,'a.py'))==bool(body)
        assert 'a.py' in w[0] and 'b.py' not in w[0];assert 'two.py' in edges(g,'b.py')[0]['to']


def test_same_name_fallback_only(tmp_path,monkeypatch):
    step(tmp_path,{'one.py':'def post(): pass','guess.py':'post()','explicit.py':'from one import post\npost()'},monkeypatch)
    for body in ('def post(): pass',None):
        g,w,_=step(tmp_path,{'two.py':body},monkeypatch)
        assert bool(edges(g,'guess.py'))==(not bool(body));assert 'one.py' in edges(g,'explicit.py')[0]['to']
        assert 'guess.py' in w[0] and 'explicit.py' not in w[0]


def test_alias_shadow_and_import_line(tmp_path,monkeypatch):
    step(tmp_path,{'one.py':'def post(): pass','two.py':'def post(): pass','client.py':'from one import post as send\nsend()','b.py':'from two import post\npost()'},monkeypatch)
    for txt,expected,line in [('from one import post as send\nsend = None\nsend()',None,None),('\nfrom one import post as send\nsend()','one.py',2),('from two import post as send\nsend()','two.py',1)]:
        g,w,_=step(tmp_path,{'client.py':txt},monkeypatch);a=edges(g,'client.py');assert bool(a)==bool(expected)
        if a:assert expected in a[0]['to'] and a[0]['sites'][0][2][0][1]==line
        assert 'b.py' not in w[0]


def test_base_class_change(tmp_path,monkeypatch):
    step(tmp_path,{'base.py':'class Parent: pass','child.py':'from base import Parent\nclass Child(Parent): pass','other.py':'def foo(): pass','b.py':'from other import foo\nfoo()'},monkeypatch)
    for txt,exists in [('def Parent(): pass',False),('class Parent: pass',True)]:
        g,w,_=step(tmp_path,{'base.py':txt},monkeypatch);assert bool(edges(g,'child.py','inherits'))==exists;assert 'b.py' not in w[0]


def test_package_init_relative_cycle(tmp_path,monkeypatch):
    step(tmp_path,{'pkg/__init__.py':'from .one import post','pkg/one.py':'def post(): pass','pkg/two.py':'def post(): pass','client.py':'from pkg import post\npost()','b.py':'from spare import post\npost()','spare.py':'def post(): pass','pkg/cycle.py':'from . import post'},monkeypatch)
    for txt,expected in [('from .two import post','pkg/two.py'),('from .cycle import post',None),('\nfrom .one import post','pkg/one.py')]:
        g,w,_=step(tmp_path,{'pkg/__init__.py':txt},monkeypatch);a=edges(g,'client.py');assert bool(a)==bool(expected)
        if a:assert expected in a[0]['to']
        assert 'b.py' not in w[0]


def test_guard_added_and_removed(tmp_path,monkeypatch):
    step(tmp_path,{'pkg/mod.py':'def post(): pass','client.py':'from pkg.mod import post\npost()','other.py':'def f(): pass','b.py':'from other import f\nf()'},monkeypatch)
    for body in ('# package',None):
        g,w,_=step(tmp_path,{'pkg/__init__.py':body},monkeypatch);a=edges(g,'client.py')[0];assert ('pkg/__init__.py' in a['sites'][0][3])==bool(body)
        assert 'b.py' not in w[0]


def test_case_change_in_path(tmp_path,monkeypatch):
    step(tmp_path,{'Case.py':'def run(): pass','client.py':'from Case import run\nrun()','two.py':'def run(): pass','b.py':'from two import run\nrun()'},monkeypatch)
    for edits,expected in [({'Case.py':None,'case.py':'def run(): pass'},False),({'case.py':None,'Case.py':'def run(): pass'},True)]:
        g,w,_=step(tmp_path,edits,monkeypatch);assert bool(edges(g,'client.py'))==expected;assert 'b.py' not in w[0]


def test_unknown_parse_safe_fallback(tmp_path,monkeypatch):
    step(tmp_path,{'one.py':'def post(): pass','client.py':'from one import post\npost()','b.py':'from two import post\npost()','two.py':'def post(): pass'},monkeypatch)
    _,w,_=step(tmp_path,{'one.py':'def post('},monkeypatch);assert w[3]['dependencies']['reason']=='parse_error' and not w[3]['dependencies']['reused_calls'];assert 'b.py' in w[0]

