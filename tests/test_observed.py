"""Opt-in observations over a real graph, with source, profile and provenance checks."""
import json
from pathlib import Path
import subprocess
import sys
import types
from types import SimpleNamespace
import pytest

from projectmap import observed as obs, scip
from projectmap.build import build_graph
from projectmap.compact_source import CompactSource
from projectmap.freshness import update
from projectmap.mcp_server import Graph
from projectmap.reading import ReadingClient
from projectmap.release import scoped_graph
from projectmap.task_tools import get_symbol_source

SOURCE = """class Account:
    def go(self, value=None):
        return self.post(value)
    def post(self, v):
        return 'queued'
class Fast(Account):
    def post(self, v):
        return 'done'
class Alias(Account):
    pass
def twice(x):
    return x.post(1), x.post(2)
"""
AT = dict(at='accounts.py:3', query='self.post')
ARG = dict(AT, receiver='accounts.Fast')
LIST = dict(AT, receiver='?')


def attach(g, file):
    return obs.command(g.root, SimpleNamespace(detach=False, status=False, attach=file, at=None))


def answer(g, args=ARG):
    return json.loads(get_symbol_source(g, args))


@pytest.fixture
def case(tmp_path):
    p = tmp_path / 'accounts.py'
    p.write_bytes(SOURCE.encode())
    (tmp_path / 'other.py').write_bytes(b'pass\n')
    graph = tmp_path / '.projectmap/out/graph.json'
    graph.parent.mkdir(parents=True)
    graph.write_text(json.dumps(build_graph(tmp_path, history_limit=0)), 'utf8')
    g = Graph(tmp_path, graph)
    mod = types.ModuleType('accounts')
    exec(compile(SOURCE, str(p), 'exec', dont_inherit=True), mod.__dict__)
    with obs.Capture(tmp_path) as c:
        mod.Account().go('private-value')
        mod.Fast().go()
        mod.Alias().go()
        mod.twice(mod.Fast())
    log = tmp_path / '.projectmap/test.json'
    c.save(log)
    assert 'private-value' not in log.read_text('utf8')
    assert str(tmp_path) not in log.read_text('utf8')
    assert attach(g, log)['entries'] == 3
    return g, c, log, mod


def test_known_class_and_unchanged_default(case):
    g, c, log, mod = case
    assert answer(g)['span'][0] == 7
    assert answer(g, dict(ARG,receiver='accounts.Account'))['span'][0] == 4
    assert answer(g, dict(ARG,receiver='accounts.Alias'))['span'][0] == 4
    assert answer(g, LIST)['receivers'] == ['accounts.Account','accounts.Alias','accounts.Fast']
    assert 'path' not in answer(g, LIST)
    with pytest.raises(ValueError):
        answer(g, AT)
    with pytest.raises(FileExistsError):
        c.save(log)


@pytest.mark.parametrize('bad', [
    dict(ARG,receiver='accounts.Unknown'), dict(ARG,receiver=''), dict(query='accounts.py::Fast.post',receiver='accounts.Fast'),
    dict(ARG,at='accounts.py:12',query='x.post'), dict(ARG,query='self.other'),
    dict(ARG,at='../accounts.py:3'), dict(LIST,signature_only=True), dict(LIST,max_tokens=1)])
def test_bad_calls(case, bad):
    with pytest.raises(ValueError):
        answer(case[0], bad)


@pytest.mark.parametrize('change', ['edit','remove','add','source','corrupt','detach','wrong_line'])
def test_freshness_even_after_success(case, change):
    g, c, log, mod = case
    assert answer(g)['observed']['trace'] == obs.digest(log.read_bytes())
    other = g.root / 'other.py'
    if change == 'edit':
        other.write_bytes(b'x=1')
    elif change == 'remove':
        other.unlink()
    elif change == 'add':
        (g.root/'new.py').write_bytes(b'pass')
    elif change == 'source':
        (g.root/'accounts.py').write_bytes(SOURCE.encode()+b'# change')
    elif change == 'corrupt':
        (g.root/obs.STORE).write_bytes(b'{}')
    elif change == 'detach':
        obs.command(g.root, SimpleNamespace(detach=True))
    else:
        g.nodes['sym:accounts.py::Fast.post']['line'] += 1
    with pytest.raises(ValueError):
        answer(g)


def test_profile_denies_class_names_and_source(case, monkeypatch):
    g = case[0]
    assert answer(g)['lines']
    profile = scoped_graph(g, {'pins': ['accounts.py']})
    original = Path.read_bytes
    def guard(path):
        assert path.name != 'other.py'
        return original(path)
    monkeypatch.setattr(Path, 'read_bytes', guard)
    for args in (ARG, LIST):
        with pytest.raises(ValueError,match='профиль'):
            answer(profile,args)


def test_bad_attach_preserves_trace_and_ambiguity_fails(case):
    g, c, log, mod = case
    saved = answer(g)
    log.write_bytes(b'{')
    with pytest.raises(ValueError):
        attach(g, log)
    assert answer(g) == saved
    events = c.report['events']
    row = next(r.copy() for r in events if r[4]=='accounts.Account')
    row[4]='accounts.Fast'
    events.append(row)
    alt=log.with_name('ambiguous.json')
    c.save(alt)
    assert attach(g, alt)['ambiguous']==1
    with pytest.raises(ValueError,match='однозначного'):
        answer(g)


def test_trace_replaced_during_read(case, monkeypatch):
    from projectmap import source_window
    g, c, log, mod = case
    old = source_window.excerpt
    def changed(*a, **kw):
        text = old(*a, **kw)
        (g.root/obs.STORE).write_bytes(b'{}')
        return text
    monkeypatch.setattr(source_window, 'excerpt', changed)
    with pytest.raises(ValueError):
        answer(g)


def test_receipts_do_not_transfer_across_classes_or_logs(case):
    g, c, log, mod = case
    args = dict(AT,receiver='accounts.Account',session='keep')
    first = answer(g,args)
    assert answer(g,dict(args,since=first['receipt']))['view']=='unchanged'
    alias = answer(g,dict(args,receiver='accounts.Alias',since=first['receipt']))
    assert alias['reset'] and alias['lines']
    with obs.Capture(g.root) as later:
        mod.Account().go()
    alt=log.with_name('second.json')
    later.save(alt)
    attach(g,alt)
    repeat=answer(g,dict(args,since=first['receipt']))
    assert repeat['reset'] and repeat['lines']


def test_compact_and_reading_client(case):
    g = case[0]
    fn = CompactSource(get_symbol_source)
    assert 'accounts.Fast' in json.loads(fn(g,LIST))['receivers']
    assert '[observed accounts.Fast]' in fn(g,dict(ARG,session='s'))
    def rpc(name, **args):
        return fn(g,args),False
    client=ReadingClient(rpc)
    row=client.source('self.post',at=AT['at'],receiver=ARG['receiver'])
    assert row.lines[0]==7 and '[observed accounts.Fast]' in row.text
    def fake(name,**args):
        result=answer(g,args)
        result.pop('observed')
        return json.dumps(result),False
    with pytest.raises(ValueError,match='observation'):
        ReadingClient(fake).source('self.post',at=AT['at'],receiver=ARG['receiver'])


@pytest.mark.parametrize('entry', [None, ('sym:accounts.py::Account.post',{})])
def test_scip_conflict_is_never_overridden(case,monkeypatch,entry):
    g=case[0]
    key=('accounts.py',3,'self.post')
    monkeypatch.setattr(scip,'_active',lambda graph: ({},{key:entry}))
    with pytest.raises(ValueError):
        answer(g)
    monkeypatch.setattr(scip,'_active',lambda graph: ({},{key:'overridden'}))
    assert answer(g)['span'][0]==7
    with pytest.raises(ValueError):
        answer(g,AT)
    with pytest.raises(ValueError):
        scip.choose(g,*key,'sym:accounts.py::Account.post',observed_id='sym:accounts.py::Fast.post')


def test_capture_respects_profiler_and_app_exception(case):
    g, c, log, mod = case
    before=sys.getprofile()
    try:
        def other(*args):
            pass
        sys.setprofile(other)
        with pytest.raises(RuntimeError):
            with obs.Capture(g.root):
                pass
        assert sys.getprofile() is other
    finally:
        sys.setprofile(before)
    with pytest.raises(RuntimeError,match="application"):
        with obs.Capture(g.root) as failed:
            raise RuntimeError("application")
    assert failed.report is None and sys.getprofile() is before


def test_old_code_and_changed_sources_are_rejected(case):
    g, c, log, mod = case
    (g.root/'accounts.py').write_bytes(SOURCE.replace('done','late').encode())
    with pytest.raises(ValueError):
        with obs.Capture(g.root):
            mod.Fast().go()
    with pytest.raises(ValueError):
        with obs.Capture(g.root):
            (g.root/'other.py').write_bytes(b'# edit')


def test_git_ignored_root_preserves_existing_map(tmp_path):
    subprocess.run(['git','init','-q',str(tmp_path)],check=True)
    (tmp_path/'.gitignore').write_text('experiment/\n')
    root=tmp_path/'experiment'
    current=root/'.projectmap/out/graph.json'
    current.parent.mkdir(parents=True)
    current.write_bytes(b'previous')
    (root/'source.py').write_bytes(b'pass')
    with pytest.raises(ValueError,match='Git'):
        update(root)
    assert current.read_bytes()==b'previous'
