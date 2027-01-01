"""S2: static BSL write witness is narrower than a metadata reference."""
import json,subprocess,sys
from pathlib import Path
import pytest
from projectmap.freshness import update
from projectmap.mcp_server import Graph,handle
from projectmap.task_tools import trace_flow
from test_bsl_flow_1p0 import prepare,put,COMMON,ALT,META,MODULE,MD

BODY='Procedure Work() Export\n    Item = Catalogs.Items.CreateItem();\n    Item.Description = "Example";\n    Item.Write();\nEndProcedure\n'
RUS='Процедура Work() Экспорт\n    Объект = Справочники.Items.СоздатьЭлемент();\n    Объект.Наименование = "Пример";\n    Объект.Записать();\nКонецПроцедуры\n'

def graph(root):return Graph(root,root/'.projectmap/out/graph.json')
def writes(g):return [e for e in g.data['edges'] if e.get('how')=='bsl_static_write']
def view(g):return trace_flow(g,{'query':'Click','target':META,'effect':'write'})

@pytest.mark.parametrize('body',[BODY,RUS])
def test_exact_write_and_legacy_reference(tmp_path,body):
    prepare(tmp_path);put(tmp_path,COMMON,body);assert update(tmp_path)==0
    g=graph(tmp_path);rows=writes(g);assert len(rows)==1
    e=rows[0];assert e['from'].endswith('::Work') and e['to']=='file:'+META and e['line']==4 and e['factory_line']==2 and e['metadata_line']==1 and e['runtime_observed'] is False
    result=view(g);assert COMMON+':4' in result and 'factory line 2' in result and 'runtime not observed' in result and ALT not in result
    ref=trace_flow(g,{'query':'Click','target':META});assert COMMON+':2' in ref and 'write site' not in ref
    r=handle({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'trace_flow','arguments':{'query':'Click','target':META,'effect':'write'}}},g)
    assert not r['result']['isError'] and 'Static 1C write site' in r['result']['content'][0]['text']

@pytest.mark.parametrize('body',[
    BODY.replace('Item.Description = "Example";','Item = Unknown();'),
    BODY.replace('Item.Description = "Example";','Alias = Item;').replace('Item.Write();','Alias.Write();'),
    BODY.replace('Item.Description = "Example";','Execute("Item.Write()");'),
    BODY.replace('Item.Description = "Example";','If Enabled Then').replace('Item.Write();','Item.Write();\n    EndIf;'),
    BODY.replace('Item.Write();','// Item.Write();\n    S = "Item.Write()";'),
    BODY.replace('Item.Write();','Item.Write(UnknownMode);'),
    BODY.replace('Item.Description = "Example";','Other(Item);'),
])
def test_unknown_flow_no_write_proof(tmp_path,body):
    prepare(tmp_path);put(tmp_path,COMMON,body);assert update(tmp_path)==0
    g=graph(tmp_path);assert not writes(g)
    assert 'No verified static BSL write witness' in view(g)


def test_extension_duplicate_refuses_stale_and_rebuilt(tmp_path):
    prepare(tmp_path);put(tmp_path,COMMON,BODY);assert update(tmp_path)==0;g=graph(tmp_path);assert 'Static 1C write site' in view(g)
    put(tmp_path,'Extension/'+COMMON,BODY)
    with pytest.raises(ValueError,match='current verified graph'):view(g)
    assert update(tmp_path)==0;assert 'No verified static BSL write witness' in view(graph(tmp_path))
    (tmp_path/'Extension'/COMMON).unlink();put(tmp_path,'Extension/'+META,MD);assert update(tmp_path)==0
    assert not writes(graph(tmp_path));assert 'No verified static BSL write witness' in view(graph(tmp_path))


def test_cli_actual_write_mode(tmp_path):
    prepare(tmp_path);put(tmp_path,COMMON,BODY);assert update(tmp_path)==0
    kit=Path(__file__).resolve().parents[1];cmd=[sys.executable,'-B','-X','utf8',str(kit/'map.py'),'call','--root',str(tmp_path),'--no-models','trace_flow','--query','Click','--target',META,'--args',json.dumps({'effect':'write'})]
    r=subprocess.run(cmd,capture_output=True,encoding='utf8',timeout=60);assert r.returncode==0 and 'Static 1C write site' in r.stdout,(r.stdout,r.stderr)
