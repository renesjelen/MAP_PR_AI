"""A1: externally navigable budgeted ranking and negative controls."""
import json
import re
import pytest
from projectmap.build import build_graph
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.task_tools import task_context
from projectmap.budget import counter


def make_graph(root, files):
    for path,text in files.items():
        p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,encoding='utf8')
    p=root/'.projectmap/out/graph.json';p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(build_graph(root,history_limit=0)),encoding='utf8')
    return Graph(root,p)


def cursor(text):
    m=re.search(r'offset=(\d+) since=([a-f0-9]{32})',text)
    return {'offset':int(m[1]),'since':m[2]} if m else None


def test_exact_over_100_pages_and_repeated_cursor(tmp_path):
    root=tmp_path;files={f'd{i:03}/m.py':'def ReadRecord():\n    return 3\n' for i in range(129)}
    g=make_graph(root,files); args={'query':'ReadRecord','max_tokens':750};seen=[];pages=0
    while True:
        text=task_context(g,args);assert counter(root)(text)<=750
        assert text==task_context(g,args)
        seen.extend(re.findall(r'(d\d+/m\.py::ReadRecord):1',text));pages+=1
        next_args=cursor(text)
        if not next_args:break
        assert pages<130;args={**args,**next_args}
    assert len(seen)==len(set(seen))==129
    assert set(seen)=={p+'::ReadRecord' for p in files}


def test_cursor_stale_and_wrong_scope(tmp_path):
    g=make_graph(tmp_path,{f'd{i:03}/m.py':'def ReadRecord():\n    return 3\n' for i in range(30)})
    args={'query':'ReadRecord','max_tokens':240};text=task_context(g,args);next_args=cursor(text);assert next_args
    with pytest.raises(ValueError):task_context(g,{**args,**next_args,'query':'different'})
    limited=scoped_graph(g,{'pins':{'d000/m.py','d001/m.py'}})
    with pytest.raises(ValueError):task_context(limited,{**args,**next_args})
    (tmp_path/'d029/m.py').write_text('def ReadRecord():\n    return 9\n',encoding='utf8')
    assert 'Обновите индекс' in task_context(g,{**args,**next_args})


def test_diverse_named_components_and_tests(tmp_path):
    files={}
    for facet in ('alpha','beta'):
        files[f'components/{facet}/loader.py']='def ReadRecord(RecordRef):\n    if not RecordRef: raise ValueError("missing")\n    return RecordRef\n\ndef WriteRecord(RecordRef):\n    return RecordRef\n'
        files[f'components/{facet}/test_loader.py']='def test_ReadRecord_EmptyRecordRef():\n    assert False\n\ndef test_WriteRecord_NoRecordRef():\n    assert True\n'
    for i in range(12):files[f'noise{i}/junk.py']=f'def alphaRecord{i}():\n    return "alpha beta record ref session"\n'
    g=make_graph(tmp_path,files);q='Сравнить чтение записи alpha и beta, обработку отсутствующего RecordRef и тест'
    result=task_context(g,{'query':q,'max_tokens':750});rows=result.splitlines()
    assert counter(tmp_path)(result)<=750
    assert 'components/alpha/loader.py:1 ReadRecord' in rows[0]
    assert 'components/beta/loader.py:1 ReadRecord' in rows[1]
    assert any('components/alpha/test_loader.py:1 test_ReadRecord_EmptyRecordRef' in x for x in rows[:4])
    assert any('components/beta/test_loader.py:1 test_ReadRecord_EmptyRecordRef' in x for x in rows[:4])


def test_qualified_query_does_not_inflate_with_namesakes(tmp_path):
    g=make_graph(tmp_path,{'a.py':'def f():\n    pass\n','b.py':'def f():\n    pass\n'})
    result=task_context(g,{'query':'a.py::f','max_tokens':750})
    assert result.startswith('a.py:1 f') and 'b.py' not in result