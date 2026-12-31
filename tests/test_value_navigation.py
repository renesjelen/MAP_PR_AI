"""General path evidence and fallback navigation for open questions."""
import json
from projectmap.explore import explore
from projectmap.task_tools import get_symbol_source
from test_nav1p0 import prepared


def test_path_term_distinguishes_duplicate_calls(tmp_path):
    files={'shipping/manifest.py':'from calc.weights import compute\ndef request(): return compute(4)\n','calc/weights.py':'def compute(q): return q*2\n'}
    files.update({f'stash/part_{i}.py':'def compute(q): return q*2\n' for i in range(24)})
    g=prepared(tmp_path,files);r=json.loads(explore(g,{'query':'manifest compute shipping quantity'}))
    assert r['status']=='hypothesis' and r['target'] is None
    assert r['alternatives'][0]['path']=='shipping/manifest.py'
    assert any(a['path']=='calc/weights.py' for a in r['alternatives'][:3])
    a=r['alternatives'][0];assert a['inspect_query']=='shipping/manifest.py::request'
    s=json.loads(get_symbol_source(g,{'query':a['inspect_query'],'max_tokens':512}));assert s['path']==a['path'] and s['lines']


def test_no_match_entry_hint_does_not_confirm(tmp_path):
    g=prepared(tmp_path,{'services/jobs.py':'from policy.limit import clamp\ndef run(): return clamp(9)\n','policy/limit.py':'def clamp(x): return x\n','samples/unused.py':'def clamp(x): return x\n'})
    r=json.loads(explore(g,{'query':'zzzz noanswer tokenzz'}))
    assert r['status']=='not_found' and r['target'] is None and r['alternatives']==[]
    paths={a['path'] for a in r['entry_candidates']};assert 'services/jobs.py' in paths and 'samples/unused.py' not in paths
    assert all(a['basis']=='visible_graph_entry_candidate' for a in r['entry_candidates'])
