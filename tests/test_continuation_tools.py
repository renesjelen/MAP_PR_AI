from types import SimpleNamespace
import pytest

from projectmap import continuation_tools as ct, task_tools, ts_links


def test_variants(monkeypatch):
    nodes = {}
    for i in range(23):
        path = f'{i:02}' + ('_test.go' if i < 12 else '.go')
        key = 'sym:' + path + '::Agent.ReadSession'
        nodes[key] = dict(id=key, path=path, line=7, label='ReadSession')
    graph = SimpleNamespace(nodes=nodes)
    keys = [k[4:] for k in nodes]
    monkeypatch.setattr(task_tools, '_checked', lambda *_: '')
    answer = task_tools._variants(graph, keys, 'ReadSession', '', len, 330)
    assert '23' in answer and '12.go' in answer and '17.go' in answer and len(answer) <= 330
    assert '00_test.go' in task_tools._variants(graph, keys, 'ReadSession', 'test', len, 160)
    def stale(*_):
        raise ValueError()
    monkeypatch.setattr(task_tools, '_checked', stale)
    assert task_tools._variants(graph, keys, 'ReadSession', '', len, 330) == 'Обновите индекс'


def test_pair():
    def event(kind, **kw):
        return dict(kind=kind, ms=3, input_tokens=2, output_tokens=1, **kw)
    left = dict(task='fix', model='m', budget=100, known_files=['a'], checkpoint='rev',
                condition='search', events=[event('read', path='a'), event('check', passed=False),
                event('edit', before='a', after='b'), event('finish', success=True)])
    right = dict(left, condition='map', events=[event('map'), event('finish', success=False)])
    result = ct.pair(left, right)
    assert result['left']['repair_after_failure'] == 3
    assert result['left']['repeated_reads'] == 1 and result['token_delta'] == -6
    assert not result['right']['reported_success']
    for bad in [dict(right, checkpoint='other'), left, dict(right, events=left['events'][:-1])]:
        with pytest.raises(ValueError):
            ct.pair(left, bad)


def test_ts(tmp_path, monkeypatch):
    pytest.importorskip('google.protobuf')
    from projectmap.scip_wire import Index
    index = Index()
    index.metadata.project_root = tmp_path.as_uri()
    texts = {'a.ts':'function f() {}', 'b.ts':'f()'}
    for path, col in [('a.ts',9), ('b.ts',0)]:
        doc = index.documents.add(relative_path=path, position_encoding=2, text=texts[path])
        doc.occurrences.add(symbol='pkg/f', range=[0,col,col+1], symbol_roles=int(path=='a.ts'))
    nodes = {'file:'+p:dict(kind='file') for p in texts}
    nodes['id'] = dict(kind='symbol', path='a.ts', line=1, label='f', id='id')
    graph = SimpleNamespace(root=tmp_path, nodes=nodes)
    monkeypatch.setattr(ts_links, '_checked', lambda g,p: texts[p])
    data = ts_links.decode(graph, index)
    assert data['incoming'] == {'id':[0]} and data['references'][0]['path']=='b.ts'
    nodes['other'] = dict(nodes['id'], id='other')
    assert not ts_links.decode(graph, index)['references']
    texts['b.ts'] = 'g()'
    with pytest.raises(ValueError):
        ts_links.decode(graph, index)


def test_line(tmp_path, monkeypatch):
    from test_handoff_resume_usability_dev01 import repo
    root, git = repo(tmp_path, monkeypatch)
    assert ct.explain(root, 'app.py', 1)['commit'] == git('rev-parse','HEAD').decode().strip()
    (root/'app.py').write_text('changed')
    assert ct.explain(root, 'app.py', 1)['commit'] is None
    with pytest.raises(ValueError):
        ct.explain(root, '../secret', 1)


def test_history(tmp_path, monkeypatch):
    from test_rc5_runner_repair_01 import prepared, TASK, CHECK
    from projectmap import check_runner
    root = prepared(tmp_path, monkeypatch)
    check_runner.run(root, TASK, CHECK)
    assert check_runner.advice(root, TASK)['checks'][0]['transition'] == 'PASS->PASS'
    (root/'app.py').write_text('changed')
    info = check_runner.advice(root, TASK)['checks'][0]
    assert info['changed_inputs'] == ['app.py'] and info['rerun_required']
