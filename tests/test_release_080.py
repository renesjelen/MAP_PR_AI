from __future__ import annotations

import io
import os
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from projectmap.adapter_bindings import rules
from projectmap.bsl_bridge import bsl_report, snapshot, LocalMCP
from projectmap.build import build_graph
from projectmap.context import tracked_files
from projectmap.freshness import update, verify
from projectmap.insights import architecture, quality
from projectmap.lang_bsl import extract_bsl
from projectmap.mcp_server import Graph
from projectmap.observations import Recorder, load, location, save, trace_report
from projectmap.release import selected, scoped_graph
from projectmap.task_tools import get_symbol_source,trace_flow
from projectmap.view import build_view

TOOL=Path(__file__).resolve().parents[1]
MODULE='CommonModules/Склад/Ext/Module.bsl'


def put(root,name,value):
    p=root/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(value if isinstance(value,str) else json.dumps(value,ensure_ascii=False),encoding='utf8')
    return p


@pytest.fixture
def catalog(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL/'assets/grammars'))
    r=tmp_path/'catalog'
    shutil.copytree(TOOL/'examples/polyglot',r)
    assert update(r)==0
    return Graph(r,r/'.projectmap/out/graph.json')


def record(g,name='cart',profile=None):
    f=runpy.run_path(str(g.root/'demo.py'))
    with Recorder(g.root,name,profile=profile):
        for i in range(3):
            assert f['checkout']([2,i])==2+i


def test_polyglot_architecture_and_quality(catalog):
    g=catalog
    assert verify(g.root,complete=True)['ok']
    a=json.loads(architecture(g,{}))
    assert set(a['languages'])=={'bsl','javascript','csharp','cpp','rust','python'}
    assert set(a['routes'])=={'axum','aspnet-minimal','cpp-httplib','custom.tiny'}
    assert 'client-api' in a['signals'] and 'axum' in a['technologies']
    assert any(e['relation']=='calls_api' for e in a['boundaries'])
    v=build_view(g.data)
    assert v['analysis']['routes']==4 and v['analysis']['inferred']>=4
    assert any('calls_api' in e['rels'] for e in v['edges'])
    q=json.loads(quality(g,{}))
    assert q['fresh'] and q['parser_issues']==0 and q['overloaded_bodies']==4
    assert q['resolution']['ambiguous']>0 and q['unfinished']==0
    assert not q['tests_executed']


def test_cross_language_flows(catalog):
    for source,dest,via in [('showStock','warehouse/src/inventory.rs::read','GET /stock'),
                           ('showOrder','Program.Order','GET /order'),
                           ('showPrice','price','GET /price'),
                           ('showNews','listNews','GET /news'),
                           ('проверить','остаток','Module.bsl')]:
        assert via in trace_flow(catalog,dict(query=source,target=dest))
    assert any(e.get('how')=='rust_mod' for e in catalog.data['edges'])


def test_overloaded_bodies_are_distinct(catalog):
    g=catalog
    for func in ['billing/Program.cs::Program.Format','price/price.cpp::amount']:
        with pytest.raises(ValueError):
            get_symbol_source(g,{'query':func})
        one,two=[get_symbol_source(g,{'query':func+'#'+n}) for n in ('1','2')]
        assert one!=two and 'int ' in one
    assert not any(e['to'].endswith(('Format#1','Format#2')) and e['rel']=='calls' for e in g.data['edges'])


def test_bsl_header_scope_and_mask():
    body='''// Процедура Лишняя()
Функция Остаток(
    Код,
    Порог = 0) Экспорт
    // FakeCall()
    Текст = "Текст(""Еще()"")
    |Тоже()";
    Возврат Вычислить(Код);
КонецФункции
Procedure Run() Export
    DoSomething();
EndProcedure
'''
    f=extract_bsl('File.bsl',body)
    assert not f.error and [s.name for s in f.symbols]==['Остаток','Run']
    assert [c.callee for c in f.calls]==['Вычислить','DoSomething']
    a,b=f.symbols[0].span
    assert body.encode()[a:b].decode().strip().endswith('КонецФункции')
    assert extract_bsl('a.os','Процедура Запуск()').error


def test_ambiguous_common_modules_never_guessed(tmp_path):
    for folder in ('base','extension'):
        put(tmp_path,folder+'/'+MODULE,'Функция Расход() Экспорт\nКонецФункции')
    put(tmp_path,'do.bsl','Процедура Начало()\n Склад.Расход();\nКонецПроцедуры')
    data=build_graph(tmp_path)
    assert not any(e['rel']=='calls' for e in data['edges'])
    assert next(n for n in data['nodes'] if n['id']=='file:do.bsl')['analysis']['calls']=={'ambiguous':1}


def test_project_references_and_static_rules(tmp_path):
    put(tmp_path,'a/a.csproj','<Project><ItemGroup><ProjectReference Include="../b/b.csproj"/></ItemGroup></Project>')
    put(tmp_path,'b/b.csproj','<Project/>')
    put(tmp_path,'app.py','''def serve(): pass
api.mount("/live",serve)
api.mount(prefix,serve)
# api.mount("/comment",serve)
'''
    )
    put(tmp_path,'.projectmap/adapters.json',{'schema':1,'routes':[dict(id='micro',language='python',call='api.mount',method='GET')]})
    data=build_graph(tmp_path)
    assert [n['label'] for n in data['nodes'] if n['kind']=='route']==['GET /live']
    assert any(e['rel']=='depends_on' and e['to']=='file:b/b.csproj' for e in data['edges'])


@pytest.mark.parametrize('bad',[{'schema':1,'run':'python'}, {'schema':1,'routes':[{'exec':'code'}]},
                         {'schema':1,'routes':[dict(id='a',language='cpp',call='.*',method='GET')]},
                         {'schema':1,'routes':[dict(id='a',language='cpp',call='app.get',method='GET')]*2}])
def test_bad_rules(tmp_path,bad):
    put(tmp_path,'.projectmap/adapters.json',bad)
    with pytest.raises(ValueError):
        rules(tmp_path)


def test_outdated_rules_and_parse_error(catalog):
    g=catalog
    put(g.root,'.projectmap/adapters.json',dict(schema=1,routes=[]))
    assert not json.loads(quality(g,{}))['fresh']
    put(g.root,'broken.bsl','Функция НеОкончена()')
    assert update(g.root)!=0  # changed pinned binding must fail closed
    from projectmap.freshness import sha
    model=json.loads((g.root/'.projectmap/release.json').read_text('utf8'))
    active=model['profiles']['demo']
    active['pins']['.projectmap/adapters.json']=sha(g.root/'.projectmap/adapters.json')
    active['pins']['broken.bsl']=sha(g.root/'broken.bsl')
    # The intentionally removed route cannot retain a scoped annotation proof.
    rel=active['annotation_sources'][0];claims=json.loads((g.root/rel).read_text('utf8'))
    claims['records']=[row for row in claims['records'] if not (row['section']=='routes' and row['key']=='GET /news')]
    put(g.root,rel,claims);active['pins'][rel]=sha(g.root/rel)
    put(g.root,'.projectmap/release.json',model)
    assert update(g.root)==0
    g.reload()
    q=json.loads(quality(g,{}))
    assert q['fresh'] and q['parser_issues']==1 and q['issues'][0]['path']=='broken.bsl'


def test_traces_do_not_affect_index(catalog):
    g=catalog
    record(g,profile='demo')
    _,profile=selected(g,{'profile':'demo'})
    view=scoped_graph(g,profile)
    out=json.loads(trace_report(view,dict(query='cart',profile='demo',journey='CART-1')))
    assert out['calls']==9 and out['journey']['ordered_subsequence']
    assert out['observed_only']==0 and len(out['edges'])==2
    assert json.loads(quality(view,{'profile':'demo'}))['journey_edges']=={'static':2}
    assert not any('observations' in p for p in tracked_files(g.root))
    assert verify(g.root,complete=True)['ok']
    with pytest.raises(ValueError):
        trace_report(g,dict(query='cart'))
    with pytest.raises(ValueError):
        record(g)


def test_dynamic_callback_is_detected(tmp_path):
    p=put(tmp_path,'example.py','def calc(): return "private example value"\ndef run(f): return f()\n')
    assert update(tmp_path)==0
    g=Graph(tmp_path,tmp_path/'.projectmap/out/graph.json')
    ns=runpy.run_path(str(p))
    with Recorder(tmp_path,'dynamic'):
        ns['run'](ns['calc'])
    out=json.loads(trace_report(g,{'query':'dynamic'}))
    assert out['observed_only']==1
    assert 'private example value' not in location(tmp_path,'dynamic').read_text(encoding='utf8')
    p.write_text('pass\n',encoding='utf8')
    with pytest.raises(ValueError):
        trace_report(g,{'query':'dynamic'})


@pytest.mark.parametrize('mutation',[{'id':1},{'parent':99},{'start_ns':-1},{'symbol':'bad.py::unknown'},{'params':'sensitive'},{'end_ns':True}])
def test_invalid_spans(catalog,mutation):
    record(catalog)
    data=load(catalog.root,'cart','trace')
    data['spans'][1].update(mutation)
    save(catalog.root,'bad',data)
    with pytest.raises(ValueError):
        trace_report(catalog,{'query':'bad'})


@pytest.mark.parametrize('value',['../other','C:/test','name.json','CON',''])
def test_observation_name_safety(tmp_path,value):
    with pytest.raises(ValueError):
        location(tmp_path,value)


def test_trace_restores_profiler_on_exception(catalog):
    with pytest.raises(RuntimeError):
        with Recorder(catalog.root,'x'):
            raise RuntimeError()
    assert sys.getprofile() is None and not location(catalog.root,'x').exists()


def test_bsl_loopback_http_and_sse(catalog,monkeypatch):
    calls=[]
    class Reply(io.BytesIO):
        status=200
        def getheader(self,name,default=None):
            if name=='Content-Type':
                return 'text/event-stream' if self.sse else 'application/json'
            return 'test-session'
    class Transport:
        def __init__(self,host,port,timeout):
            assert host=='127.0.0.1' and port in (8000,9121)
            self.port=port
        def request(self,verb,path,body,headers):
            assert (verb,path)==('POST','/mcp')
            data=json.loads(body)
            method=data['method']
            name,key=('get_object_details','name') if self.port==8000 else ('get_symbols_overview','relative_path')
            calls.append(method)
            if method=='initialize':
                result={'protocolVersion':'2025-06-18'}
            else:
                assert headers['Mcp-Session-Id']=='test-session'
                if method=='tools/list':
                    result={'tools':[dict(name=name,inputSchema={'properties':{key:{}},'required':[key]})]}
                elif method=='tools/call':
                    assert data['params']['name']==name
                    result={'content':[dict(type='text',text='{"Function":["Остаток"],"code":"private"}')]}
                else:
                    assert method=='notifications/initialized'
                    result={}
            msg=json.dumps(dict(jsonrpc='2.0',id=data.get('id'),result=result)).encode()
            self.reply=Reply(b'event: message\ndata: '+msg+b'\n\n' if self.port==9121 else msg)
            self.reply.sse=self.port==9121
        def getresponse(self):
            return self.reply
        def close(self):
            pass
    monkeypatch.setattr('http.client.HTTPConnection',Transport)
    plan=dict(schema=1,kind='bsl-plan',modules=[dict(path=MODULE,atlas=dict(name='Склад'),serena=dict(relative_path=MODULE))])
    save(catalog.root,'plan',plan)
    report=snapshot(catalog,'plan','verified',dict(atlas=8000,serena=9121))
    assert report['modules']==1 and calls.count('tools/call')==2
    assert 'private' not in location(catalog.root,'verified').read_text(encoding='utf8')
    result=json.loads(bsl_report(catalog,dict(query='verified')))
    assert result['report'][0]['both']==['Остаток'] and not result['remote_version_verified']
    assert verify(catalog.root)['ok']


def test_bsl_mismatch_rejected_before_connection(catalog):
    plan=dict(schema=1,kind='bsl-plan',modules=[dict(path=MODULE,atlas=dict(name='Склад'),serena=dict(relative_path='../another.bsl'))])
    save(catalog.root,'plan',plan)
    with pytest.raises(ValueError):
        snapshot(catalog,'plan','data',{},client=lambda port:pytest.fail('attempted to connect'))
    with pytest.raises(ValueError):
        LocalMCP(8000).call('write_file',{})


def test_stdio_queries_and_isolation(catalog):
    g=catalog
    record(g)
    meta={'io.modelcontextprotocol/protocolVersion':'2026-07-28','io.modelcontextprotocol/clientCapabilities':{}}
    def invoke(tool,**params):
        return ('tools/call',dict(name=tool,arguments=params,_meta=meta))
    calls=[('tools/list',{'_meta':meta}),invoke('architecture',profile='demo',limit=2),
           invoke('quality',profile='demo'),invoke('trace_report',query='cart'),
           invoke('trace_report',query='../file'),invoke('bsl_report',query='cart'),
           invoke('architecture',profile='missing')]
    stream=''.join(json.dumps(dict(jsonrpc='2.0',id=i,method=m,params=p))+'\n' for i,(m,p) in enumerate(calls))
    proc=subprocess.run([sys.executable,'-B','-X','utf8',str(TOOL/'map.py'),'mcp','--root',str(g.root)],
                        input=stream,text=True,capture_output=True,encoding='utf8',timeout=60,check=True)
    results=[json.loads(line)['result'] for line in proc.stdout.splitlines()]
    names=[t['name'] for t in results[0]['tools']]
    assert len(set(names))==len(names) and {'architecture','quality','trace_report','bsl_report'}<=set(names)
    assert 'bsl-sync' not in names
    body=lambda i: json.loads(results[i]['content'][0]['text'])
    assert len(body(1)['entries'])==2 and body(2)['fresh'] and body(3)['calls']==9
    assert all(r['isError'] for r in results[4:])


def test_local_owner_and_library_method(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL/'assets/grammars'))
    put(tmp_path,'A.cs','class A { void M() { Act(); } void Act() {} } class B { void Act() {} }')
    put(tmp_path,'x.py','def read_text(): pass\ndef read(p): return p.read_text()')
    data=build_graph(tmp_path)
    assert any(e['from']=='sym:A.cs::A.M' and e['to']=='sym:A.cs::A.Act' and e['how']=='self' for e in data['edges'])
    assert not any(e['to']=='sym:x.py::read_text' and e['rel']=='calls' for e in data['edges'])


def test_overload_edges_are_not_merged(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',os.environ.get('PROJECTMAP_GRAMMARS') or str(TOOL/'assets/grammars'))
    put(tmp_path,'x.cpp','void a(){} void b(){} void f(int n){ a(); } void f(double n){ b(); }')
    data=build_graph(tmp_path)
    calls={(e['from'],e['to']) for e in data['edges'] if e['rel']=='calls'}
    assert calls=={('sym:x.cpp::f#1','sym:x.cpp::a'),('sym:x.cpp::f#2','sym:x.cpp::b')}


def test_ordered_steps_not_invented(catalog):
    g=catalog
    _,prof=selected(g,{'profile':'demo'})
    view=scoped_graph(g,prof)
    record(g,profile='demo')
    trace=load(g.root,'cart','trace')
    trace['spans']=trace['spans'][:2]
    save(g.root,'partial',trace)
    result=json.loads(trace_report(view,dict(query='partial',profile='demo',journey='CART-1')))
    assert result['journey']['matched_prefix']==2 and result['journey']['absent']==['demo.py::adjust']
    assert not result['journey']['ordered_subsequence']
