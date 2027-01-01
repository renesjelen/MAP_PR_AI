from types import SimpleNamespace
from pathlib import Path
from copy import deepcopy
import json
import os
import pytest
import tiktoken

from projectmap import mcp_server
from projectmap.evidence import model_client,review,verify_task,number
from projectmap.freshness import update,sha
from projectmap.hybrid import Hybrid
from projectmap.portable import configure
from projectmap.task_tools import digest


@pytest.fixture
def enc(monkeypatch):
    folder=Path(__file__).resolve().parents[1]/'assets/tokenizer'
    monkeypatch.setenv('TIKTOKEN_CACHE_DIR',os.environ.get('TIKTOKEN_CACHE_DIR') or str(folder))
    return tiktoken.get_encoding('o200k_base')


@pytest.fixture
def fixture(tmp_path):
    text=''
    nodes={}
    choices=[]
    for i in range(22):
        name='task'+str(i)
        code=f'def {name}():\n    return {i}\n'
        start=len(text.encode())
        row=text.count('\n')+1
        text+=code
        n=dict(id='sym:a.py::'+name,label=name,path='a.py',line=row,kind='symbol',
               span=[start,len(text.encode())])
        nodes[n['id']]=n
        choices.append(n)
    text+='def client():\n    return task11()\n'
    nodes['file:a.py']=dict(id='file:a.py',kind='file',path='a.py',label='a.py',text_sha256=digest(text))
    (tmp_path/'a.py').write_text(text,encoding='utf8')
    edge=dict(rel='calls',line=46,how='unique',**{'from':'file:a.py'})
    g=SimpleNamespace(root=tmp_path,nodes=nodes,data={'edges':[]},inc={choices[11]['id']:[edge]},out={})
    return g,choices


@pytest.mark.parametrize('bad',['-1','1.0','+1','11','01','1\nnote','<think>1','',None,1,'０'])
def test_invalid_numbers(bad):
    assert number(bad,10) is None


def test_reject_then_recover(fixture,enc):
    g,nodes=fixture
    seen=[]
    seq=iter(['1','0','2','2'])
    def ask(text):
        seen.append(text)
        return next(seq)
    r=review(g,'Как вернуть 11?',nodes,ask,enc)
    assert r['status']=='review_required' and r['line']==24
    assert r['excerpt']=='return 11' and r['symbol']=='a.py::task11'
    assert len(seen)==4 and 'a.py | task0 |' not in seen[2]
    assert 'a.py | task10 |' in seen[2] and 'a.py | task20 |' not in seen[2]
    assert r['callers'][0]['how']=='unique' and '? a.py' in seen[3]
    assert r['file_sha256']==g.nodes['file:a.py']['text_sha256']


@pytest.mark.parametrize('seq,status',[(['0','0'],'insufficient_evidence'),
    (['1','0','2','0'],'insufficient_evidence'),(['10','3'],'invalid_response'),
    (['11'],'invalid_response'),(['0','4','bad'],'invalid_response')])
def test_never_fabricate(fixture,enc,seq,status):
    g,nodes=fixture
    it=iter(seq)
    r=review(g,'query',nodes,lambda p:next(it),enc)
    assert r['status']==status and 'excerpt' not in r and 'symbol' not in r


def test_stale_during_review(fixture,enc):
    g,nodes=fixture
    def ask(prompt):
        (g.root/'a.py').write_text('changed')
        return '1'
    with pytest.raises(ValueError,match='Обновите индекс'):
        review(g,'query',nodes,ask,enc)


def test_no_stale_or_private_reads(fixture,enc):
    g,nodes=fixture
    with pytest.raises(ValueError):
        review(g,'query',[dict(nodes[1],path='.env')],lambda p:pytest.fail(),enc)
    (g.root/'a.py').write_text('changed')
    with pytest.raises(ValueError,match='Обновите индекс'):
        review(g,'query',nodes,lambda p:pytest.fail(),enc)


def provider(models, answers=None):
    it=iter(answers or [])
    def request(url,payload=None):
        if url=='api/v1/models':
            return dict(models=[dict(type='llm',loaded_instances=[dict(id=k) for k in models])])
        assert url=='v1/chat/completions' and payload['model'] in models
        assert payload['max_tokens']==5 and not payload['stream'] and 'tools' not in payload
        return dict(choices=[dict(message=dict(content=next(it)),finish_reason='stop')])
    return request


def test_header_demands_body_and_keeps_real_line_numbers(fixture,enc):
    g,nodes=fixture
    seen=[]
    seq=iter(['1','1','1'])
    def ask(text):
        seen.append(text)
        return next(seq)
    r=review(g,'calculate',nodes,ask,enc)
    assert r['status']=='supported' and r['line']==2 and r['excerpt']=='return 0'
    assert len(seen)==3 and 'def task0' not in seen[2]
    assert r['attempts'][0]['expanded']


def test_only_signature_is_not_evidence(fixture,enc):
    g,nodes=fixture
    n=dict(nodes[0],span=[0,len('def task0():')])
    r=review(g,'calculate',[n],lambda msg:'1',enc)
    assert r['status']=='insufficient_evidence' and 'line' not in r


def test_bad_result_and_empty_choices(fixture,enc):
    g,nodes=fixture
    assert review(g,'foo',[],lambda p:pytest.fail(),enc)['status']=='insufficient_evidence'
    def bad(route,payload=None):
        if route=='api/v1/models':return provider(['qwen-27b'])(route)
        return dict(choices=[dict(finish_reason='length',message={'content':'1'})])
    f=lambda *args,**kwargs:nodes[:4]
    r=json.loads(verify_task(g,{'query':'foo'},f,request=bad))
    assert r['status']=='invalid_response' and 'symbol' not in r


def test_loaded_model_only():
    for ids in [[],['small'],['Qwen-27B','qwen3-27b']]:
        with pytest.raises(ValueError):
            model_client(provider(ids),None)
    assert model_client(provider(['small','swift-qwen-27b']),None)[0]=='swift-qwen-27b'
    assert model_client(provider(['a']), 'a')[0]=='a'
    with pytest.raises(ValueError):
        model_client(provider(['a']), 'not-loaded')


def test_no_service_and_no_profile(fixture,enc):
    g,_=fixture
    def down(*a):raise OSError()
    with pytest.raises(ValueError,match='LM Studio'):
        verify_task(g,{'query':'test'},lambda *a:pytest.fail(),request=down)
    with pytest.raises(ValueError,match='release.json'):
        verify_task(g,{'query':'test','profile':'fake'},lambda *a:pytest.fail(),request=down)
    with pytest.raises(ValueError):
        verify_task(g,{'query':' '},None,request=down)


def test_profile_fences_and_mcp(tmp_path,monkeypatch,enc):
    for attr in ('SERVER_NAME','TOOLS','HANDLERS'):
        monkeypatch.setattr(mcp_server,attr,deepcopy(getattr(mcp_server,attr)))
    root=tmp_path
    folder=root/'.projectmap'
    folder.mkdir()
    (folder/'config.yaml').write_text('title: QA\nadapters: auto\n')
    profiles={}
    for i,key in enumerate(['active','legacy']):
        path=root/(key+'.py')
        path.write_text(f'def calculate():\n    return {i+1}\n')
        profiles[key]={'version':str(i),'pins':{path.name:sha(path)},'journeys':{}}
    (folder/'release.json').write_text(json.dumps(dict(schema=1,active='active',profiles=profiles)))
    assert update(root)==0
    g=mcp_server.Graph(root,folder/'out/graph.json')
    api=configure(root,None)
    api=configure(root,None)
    assert len([s for s in api.tool_schemas() if s['name']=='verify_task'])==1
    monkeypatch.setattr('projectmap.descriptions.local',lambda *_:pytest.fail('Scoped model call must be blocked before inference'))
    def check(profile):
        return api.handle({'jsonrpc':'2.0','id':1,'method':'tools/call',
                           'params':{'name':'verify_task','arguments':{'query':'calculate','profile':profile}}},g)['result']
    for name in ('active','legacy'):
        result=check(name)
        assert result['isError'] and 'legacy.py' not in json.dumps(result)
    (root/'active.py').write_text('changed')
    assert check('active')['isError']
