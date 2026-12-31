"""Regression for the preplanned BSL-01 source-only route."""
import json
from pathlib import Path
import pytest
from projectmap.adapter_bsl import _metadata,_actions
from projectmap.freshness import update
from projectmap.mcp_server import Graph
from projectmap.task_tools import trace_flow

FORM='Catalogs/Items/Forms/Item/Ext/Form.xml'
MODULE='Catalogs/Items/Forms/Item/Ext/Form/Module.bsl'
COMMON='CommonModules/Server/Ext/Module.bsl'
ALT='CommonModules/Other/Ext/Module.bsl'
META='Catalogs/Items.xml'
XML='<Form xmlns="http://v8.1c.ru/8.3/xcf/logform"><Commands><Command name="Click"><Action>go</Action></Command></Commands></Form>'
MD='<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><Catalog><Properties><Name>Items</Name></Properties></Catalog></MetaDataObject>'
SRC='&AtClient\nProcedure Go()\n    run();\nEndProcedure\n&AtServer\nProcedure Run()\n    server.Work();\nEndProcedure\n'
SERVER='Procedure Work() Export\n    V = Catalogs.items.FindByCode("a");\n    // Catalogs.Fake.FindByCode("b");\n    S = "Catalogs.Fake.FindByCode()";\nEndProcedure\n'
CONFIG='knowledge: {enabled: false}\nignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n'

def put(root,p,data):
    f=root/p; f.parent.mkdir(parents=True,exist_ok=True); f.write_text(data,encoding='utf8')
    return f

def prepare(root):
    for p,s in {'.projectmap/config.yaml':CONFIG,FORM:XML,MODULE:SRC,COMMON:SERVER,ALT:SERVER,META:MD}.items():put(root,p,s)
    assert update(root)==0

def graph(root):
    return Graph(root,root/'.projectmap/out/graph.json')

def trace(root):
    return trace_flow(graph(root),{'query':'CLICK','target':META})

def test_exact_bsl_chain_and_case(tmp_path):
    prepare(tmp_path)
    r=trace(tmp_path)
    assert COMMON+':1' in r and ALT not in r and META+':1' in r
    assert MODULE+':2' in r and MODULE+':6' in r and 'runtime not observed' in r
    g=graph(tmp_path)
    assert any(e.get('how')=='bsl_explicit_metadata' and e['to']=='file:'+META for e in g.data['edges'])
    assert not any('Fake' in e['to'] for e in g.data['edges'])

def test_retarget_and_ambiguous_module(tmp_path):
    prepare(tmp_path)
    put(tmp_path,MODULE,SRC.replace('server.Work();','OTHER.wORK();'));assert update(tmp_path)==0
    assert ALT in trace(tmp_path) and COMMON not in trace(tmp_path)
    put(tmp_path,'Extension/'+ALT,SERVER);assert update(tmp_path)==0
    assert ALT not in trace(tmp_path) and COMMON not in trace(tmp_path)
    assert graph(tmp_path).nodes['file:'+MODULE]['analysis']['calls']['ambiguous']==1

def test_missing_and_duplicate_metadata(tmp_path):
    prepare(tmp_path)
    put(tmp_path,'Extension/'+META,MD);assert update(tmp_path)==0
    assert not any(e.get('how')=='bsl_explicit_metadata' for e in graph(tmp_path).data['edges'])
    assert graph(tmp_path).nodes['file:'+COMMON]['analysis']['bsl_metadata_unresolved'][0]['reason']=='ambiguous'
    assert 'runtime not observed' not in trace(tmp_path)

def test_dtd_namespace_and_filename_checks():
    assert _metadata('Catalogs/Items.xml',MD)==('Catalog','Items',1)
    assert _metadata('Catalogs/Other.xml',MD) is None
    assert _metadata('Catalogs/Items.xml',MD.replace('http://v8.1c.ru/8.3/MDClasses','urn:foreign')) is None
    assert _metadata('Catalogs/Items.xml','<!DOCTYPE x [<!ENTITY a "Items">]>'+MD.replace('>Items<','>&a;<')) is None
    assert not _actions('<!DOCTYPE x>'+XML)
    assert not _actions(XML.replace('http://v8.1c.ru/8.3/xcf/logform','urn:foreign'))

def test_duplicate_command_has_no_confident_binding(tmp_path):
    prepare(tmp_path)
    c='<Command name="click"><Action>Run</Action></Command>'
    put(tmp_path,FORM,XML.replace('</Commands>',c+'</Commands>'))
    assert update(tmp_path)==0
    g=graph(tmp_path)
    uid='ui:'+FORM+'#command:click'
    assert g.nodes[uid]['binding_status']=='ambiguous'
    assert not any(e['from']==uid and e['rel']=='handled_by' for e in g.data['edges'])

def test_stale_xml_trace_rejected_even_without_rebuild(tmp_path):
    prepare(tmp_path)
    g=graph(tmp_path)
    assert 'runtime not observed' in trace_flow(g,{'query':'Click','target':META})
    put(tmp_path,META,MD+'\n<!-- changed -->')
    with pytest.raises(ValueError):
        trace_flow(g,{'query':'Click','target':META})
