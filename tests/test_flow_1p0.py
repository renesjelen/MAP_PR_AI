import ast
from projectmap.processes import operation
from projectmap.regression import walk

def op(s):return operation(ast.parse(s,mode='eval').body)

def test_begin_is_transaction_not_write():
    assert op('db.execute("BEGIN IMMEDIATE")')==('begin','db.execute',None)
    assert op('db.execute("BEGIN IMMEDIATE; DROP TABLE a")')==('sql_unknown','db.execute',None)

def test_sql_literal_read_conservative():
    assert op('db.execute("SELECT value FROM items WHERE key=?",(key,))')==('read','db.execute','items')
    assert op('db.execute("SELECT key FROM items_v2")')==('read','db.execute','items_v2')
    assert op('db.execute("SELECT key FROM items JOIN extra ON extra.id=items.id")')==('read','db.execute',None)
    assert op('db.execute("SELECT key FROM items WHERE key IN (SELECT key FROM other)")')==('read','db.execute',None)
    assert op('db.execute(query)')==('sql_unknown','db.execute',None)

def test_ambiguous_test_influence_not_graph_coverage():
    paths=['main.py','first.py','second.py','tests/test_dispatch.py','tests/test_unrelated.py']
    g={'nodes':[{'id':'file:'+p,'kind':'file','path':p} for p in paths]+[
        {'id':'sym:tests/test_dispatch.py::test_order','kind':'symbol','path':'tests/test_dispatch.py'},
        {'id':'route:GET /x','kind':'route','path':'first.py','http_test_candidates':[{'test':'sym:tests/test_dispatch.py::test_order','line':4}],
        'contract':{'order':[{'host':'main.py','position':1}]}},
    ],'edges':[]}
    seen,_,_=walk(g,set(paths),{'main.py'},3)
    assert seen['tests/test_dispatch.py']==dict(distance=1,via='main.py',relation='calls_api',line=4,how='http_candidate',inferred=True)
    assert 'tests/test_unrelated.py' not in seen and g['edges']==[]