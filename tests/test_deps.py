"""Compare every transition with a clean build. Keep the two caches separate."""
import json
from projectmap.following import once
from projectmap.resolve import Resolver


def compare(tmp, edits):
    outputs = []
    for mode in ('warm', 'full'):
        p = tmp / mode
        p.mkdir(exist_ok=True)
        for name, text in edits.items():
            f = p / name
            if text is None:
                f.unlink()
            else:
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(text.encode())
        reply = once(p, full=mode=='full')
        if mode == 'warm':
            stats = reply['cache'].get('dependencies')
        graph = json.loads((p/reply['graph']).read_bytes())
        del graph['source']['seconds'], graph['built_at']
        outputs.append((graph, reply['processes'], reply['behavior']))
    assert outputs[0] == outputs[1]
    return outputs[0][0], stats


def test_competing_definition(tmp_path):
    init = {'service.py':'def post(): return 1',
            'guess.py':'def run(): return post()',
            'explicit.py':'from service import post\ndef send(): return post()',
            'independent.py':'def act(): return foo()'}
    for phase, edits in enumerate([init, {'other.py':'def post(): return 2'}, {'other.py':None}]):
        graph, stats = compare(tmp_path, edits)
        links = [e for e in graph['edges'] if e['rel']=='calls']
        assert [e['how'] for e in links if 'guess.py' in e['from']] == ([] if phase==1 else ['unique'])
        assert any('explicit.py' in e['from'] and 'service.py' in e['to'] and e['how']=='import' for e in links)
        if phase:
            assert stats['reused_calls'] >= 1


def test_body_edit_skips_unaffected_callers(tmp_path, monkeypatch):
    compare(tmp_path, {'a.py':'def f(): return 1','b.py':'from a import f\ndef b(): return f() + f()',
                       'tests/test_a.py':'from a import f\ndef test_f(): f()'})
    seen = []
    original = Resolver.resolve_call
    def trace(self, call):
        seen.append(call.path)
        return original(self, call)
    monkeypatch.setattr(Resolver,'resolve_call',trace)
    _, stats = compare(tmp_path, {'a.py':'def f(): return normalize_value(2)'})
    assert stats['reused_calls']==3 and stats['resolved_calls']==1
    assert seen.count('a.py')==2 and seen.count('b.py')==2 and seen.count('tests/test_a.py')==1


def test_reexport_and_shift(tmp_path):
    compare(tmp_path, {'one.py':'def send(): return 1','two.py':'def send(): return 2',
                       'bridge.py':'from one import send','main.py':'from bridge import send\nsend()'})
    for code in ('from two import send','\nfrom two import send','send = None','from one import send'):
        compare(tmp_path, {'bridge.py':code})


def test_rename_and_ambiguity(tmp_path):
    compare(tmp_path, {'lib.py':'def old(): pass','user.py':'old()\nnew()'})
    for code in ('def new(): pass','def old(): pass\n\ndef new(): pass','def new(', 'def old(): pass'):
        compare(tmp_path, {'lib.py':code})


def test_inheritance_and_missing_target(tmp_path):
    compare(tmp_path, {'lib.py':'class Parent: pass','child.py':'class Child(Parent): pass'})
    for code in ('def Parent(): pass','class Parent: pass','class Different: pass'):
        compare(tmp_path, {'lib.py':code})


def test_fallback(tmp_path):
    _, stats = compare(tmp_path, {'a.py':'def foo(): pass','b.py':'foo()'})
    assert stats['reason']=='cold_or_invalid'
    _, stats = compare(tmp_path, {'a.py':'def foo('})
    assert stats['reason']=='parse_error' and not stats['reused_calls']


def test_cache_corrupt_or_over_budget(tmp_path, monkeypatch):
    from projectmap import fact_cache
    from projectmap.dependencies import KEY
    compare(tmp_path, {'a.py':'def post(): pass','user.py':'post()'})
    saved = tmp_path/'warm'/fact_cache.STORE/'a.json'
    blob = json.loads(saved.read_bytes())
    del blob[2][KEY]
    saved.write_bytes(b'{}')
    limit = len(json.dumps(blob,ensure_ascii=False,separators=(',',':')).encode())+100
    monkeypatch.setattr(fact_cache,'LIMIT',limit)
    _, stats = compare(tmp_path, {'a.py':'def post(): return 1'})
    assert stats['reason']=='cache_limit' and stats['reused_calls']==0
    assert KEY not in json.loads(saved.with_name('b.json').read_bytes())[2]


def test_document_only_edit(tmp_path):
    compare(tmp_path, {'a.py':'def post(): pass','b.py':'post()','note.md':'first'})
    _, stats = compare(tmp_path, {'note.md':'second'})
    assert stats['resolved_calls']==0 and stats['reused_calls']==1


def test_module_added_then_removed(tmp_path):
    compare(tmp_path, {'user.py':'from missing import run as alias\nalias()'})
    for body in ('def run(): pass', None):
        graph, _ = compare(tmp_path, {'missing.py':body})
        assert any(e['rel']=='calls' for e in graph['edges'])==bool(body)
