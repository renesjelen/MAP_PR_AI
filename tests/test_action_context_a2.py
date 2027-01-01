"""A2 exact packet, source revision invalidation, and no scoped neighbor leaks."""
import json
from projectmap.build import build_graph
from projectmap.budget import counter
from projectmap.mcp_server import Graph
from projectmap.release import scoped_graph
from projectmap.reading import ReadingClient
from projectmap.task_tools import task_context


def build(root):
    p=root/'.projectmap/out/graph.json';p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(build_graph(root,history_limit=0)),encoding='utf8');return Graph(root,p)


def test_action_packet_exact_and_scope(tmp_path):
    (tmp_path/'entry.py').write_text('from engine import work\ndef entry():\n    return work(2)\n',encoding='utf8')
    (tmp_path/'engine.py').write_text('from hidden import sensitive\ndef work(x):\n    return sensitive(x)\n',encoding='utf8')
    (tmp_path/'hidden.py').write_text('def sensitive(x):\n    return x+1\n',encoding='utf8')
    g=build(tmp_path);args={'query':'engine.py::work','view':'action','focus':'sensitive','max_tokens':1500,'session':'one'}
    raw=task_context(g,args);assert counter(tmp_path)(raw)<=1500;v=json.loads(raw);assert v['view']=='action' and v['static_only'] and not v['tests_executed']
    assert v['entry']['path']=='engine.py' and v['entry']['file_text_sha256']==g.nodes['file:engine.py']['text_sha256']
    assert any(d['key']=='hidden.py::sensitive' and d['site']['line']==3 for d in v['sections']['dependencies'])
    assert any(d['key']=='entry.py::entry' and d['site']['line']==3 for d in v['sections']['consumers'])
    assert 'source' in v['sections'] and v['sections']['source']['lines']
    repeat=json.loads(task_context(g,{**args,'source_since':v['sections']['source']['receipt']}));assert repeat['sections']['source']['reused']>0 and not repeat['sections']['source']['lines']
    limited=scoped_graph(g,{'pins':{'engine.py'}});lim=task_context(limited,args);assert 'hidden.py' not in lim and 'entry.py' not in lim
    # The explicitly visible SOURCE may contain literal imported names, but no closed neighbor path.
    assert not json.loads(lim)['sections'].get('dependencies')
    tiny=task_context(g,{**args,'max_tokens':128});assert counter(tmp_path)(tiny)<=128 and json.loads(tiny)['view']=='details_required'
    whole=json.loads(task_context(g,{**args,'since':v['receipt']}));assert whole['view']=='unchanged' and whole['reuse_receipt']
    scoped=json.loads(task_context(limited,{**args,'since':v['receipt']}));assert scoped['view']=='action' and 'consumers' not in scoped['sections']
    (tmp_path/'entry.py').unlink()
    changed=build(tmp_path);delta=json.loads(task_context(changed,{**args,'since':v['receipt']}));assert delta['view']=='delta' and 'consumers' in delta['removed']
    new=json.loads(task_context(changed,{**args,'session':'new','since':v['receipt']}));assert new['view']=='action' and new['sections']['source']['lines']


def test_retired_rows_are_acknowledged_only_after_delivery():
    c=ReadingClient(lambda *args,**kw:('',True),history='chat');a=c.editor('m.py','one\ntwo\nthree\n');assert c.acknowledge(a,a.text)
    changed=c.editor('m.py','one\nnew\n');assert changed.invalidated==(1,2,3) and changed.lines==(1,2)
    assert not c.acknowledge(changed,changed.text[:-1]);retry=c.editor('m.py','one\nnew\n');assert retry.invalidated==(1,2,3)
    assert c.acknowledge(retry,retry.text);unchanged=c.editor('m.py','one\nnew\n');assert unchanged.reused==2 and not unchanged.invalidated
    c.reset('new-chat');fresh=c.editor('m.py','one\nnew\n');assert fresh.lines==(1,2) and not fresh.invalidated
# Reuse the repository's real, disposable workflow fixture, not a mock decision.
from test_change_context0150 import saved, edit, call
from projectmap.freshness import update


def test_current_authored_decision_and_changed_source(saved):
    edit(saved)
    call(saved,'change_review',True,task='UI')
    assert update(saved)==0
    g=Graph(saved,saved/'.projectmap/out/graph.json')
    args={'query':'service.py::purge','view':'action','task':'UI','session':'decision','max_tokens':3000}
    value=json.loads(task_context(g,args)); decisions=value['sections'].get('decisions',[])
    assert any(d['id']=='keep' and d['source']=='record.md' and d['source_current'] is True for d in decisions)
    (saved/'record.md').write_text('Modified source: historical decision only','utf8')
    assert update(saved)==0
    g=Graph(saved,saved/'.projectmap/out/graph.json')
    newer=json.loads(task_context(g,{**args,'since':value['receipt']}))
    assert not any(d['id']=='keep' for d in newer.get('sections',{}).get('decisions',[]))