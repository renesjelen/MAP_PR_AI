"""Static routes, UI isolation, review and continuation without running the target."""
import json
from pathlib import Path
import pytest
from projectmap.freshness import update,verify
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch
from projectmap.following import once
from projectmap.process_web import matches

CONFIG='knowledge: {enabled: false}\nignore: [".projectmap/**"]\nmap: {files: [".projectmap/out/navigation.md"]}\n'
API='''
from fastapi import FastAPI, HTTPException
from service import purge
app=FastAPI()
@app.delete("/books/{id}",status_code=204)
def remove(id:int,db):
    if id == 0:
        raise HTTPException(403)
    purge(db,id)

@app.get("/books/{id}")
def read_book(id:int,db):
    return db.get(Book,id)

@app.post("/books")
def create_book(db):
    def unused():
        db.delete(book)
    return 7
'''
SERVICE='''
import shutil
def purge(db,id):
    db.execute(delete(Chapter).where(Chapter.book==id))
    db.execute("DELETE FROM books WHERE id = ? AND note='PRIVATE_VALUE'",(id,))
    db.commit()
    shutil.rmtree(root)
'''
HTML="""<a href="/books/{{ key }}">View</a>
<button id="confirm">OK</button>
<script>
const button = document.getElementById('confirm');
button.addEventListener('click', async () => {
    await fetch('/books/23?secret=PRIVATE_VALUE',{method:'DELETE'});
});
// fetch('/books/22', {method:'DELETE'})
fetch('/books/9');
fetch('/books/20',{method:unknown});
fetch('/books/21',{method:'POST'});
fetch('https://unrelated/books/4');
</script>
"""


@pytest.fixture(autouse=True)
def bundled_grammar(monkeypatch):
    cache=Path(__file__).resolve().parents[1]/'assets/grammars'
    if cache.is_dir():
        monkeypatch.setenv('PROJECTMAP_GRAMMARS',str(cache))


def setup(root):
    for p,s in {'.projectmap/config.yaml':CONFIG,'main.py':API,'service.py':SERVICE,
                'list.html':HTML, 'tests/test_book.py':"def test_book(client):\n    client.delete('/books/23')\n"}.items():
        f=root/p
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(s,'utf8')
    assert update(root)==0


def call(root,q='',name='process_map',**extra):
    g=Graph(root,root/'.projectmap/out/graph.json',lazy=True)
    return json.loads(dispatch(name,g,dict(query=q,**extra) if q else extra))


def test_route_control_and_sql(tmp_path):
    setup(tmp_path)
    r=call(tmp_path,'delete /books/23')
    assert r['routes']==1 and r['source']=='index' and not r['runtime_verified'] and not r['tests_executed']
    b,=r['items']
    entry,=b['entries']
    assert (entry['control'],entry['event'],entry['control_line'],entry['event_line'],entry['line'])==('confirm','click',2,5,6)
    assert b['status']=='204' and b['failures'][0]['status']==403
    assert b['tests'][0]['path']=='tests/test_book.py'
    ev=call(tmp_path,'DELETE /books/23',mode='evidence',limit=100)
    assert 'PRIVATE_VALUE' not in json.dumps(ev)
    assert {e['target'] for e in ev['items'] if e.get('kind')=='delete'}=={'Chapter','books'}
    assert any(e.get('kind')=='file_delete' and e['via'][0]['callee']=='purge' for e in ev['items'])
    assert call(tmp_path,'confirm')['total']==1
    assert 'confirm' in (tmp_path/'.projectmap/out/knowledge-atlas.md').read_text('utf8')


def test_no_cross_method_or_fake_listener(tmp_path):
    setup(tmp_path)
    view,=call(tmp_path,'GET /books/23',mode='migrate')['items']
    assert view['compare'][-1]=='read'
    assert len(view['entries'])==2 and all('event' not in e for e in view['entries'])
    assert view['effects'][0]['kind']=='read'
    assert not call(tmp_path,'POST /books/42')['items']
    create,=call(tmp_path,'POST /books')['items']
    assert not create['effects'] and 'no_ui_source' in create['gaps']
    assert not matches('/books/1','/books/2') and not matches('/books/{id}','/books/1/chapter')
    assert call(tmp_path,limit=1)['next_offset']==1
    assert call(tmp_path,offset=1,limit=1)['items'][0]!=call(tmp_path,limit=1)['items'][0]
    with pytest.raises(ValueError):call(tmp_path,mode='assume')
    with pytest.raises(ValueError):call(tmp_path,limit=0)


def test_preview_effect_delta(tmp_path):
    setup(tmp_path)
    p=tmp_path/'service.py'
    p.write_text(SERVICE.replace('shutil.rmtree(root)','db.rollback()'),'utf8')
    with pytest.raises(ValueError):call(tmp_path,'DELETE /books/42')
    delta=once(tmp_path)['processes']
    assert delta['total']==1 and delta['items'][0]['lost_patterns'][0][0]=='file_delete'
    r=call(tmp_path,'DELETE /books/42',mode='migrate')
    assert r['source']=='working' and 'rollback' in r['items'][0]['compare']
    assert 'file_delete' not in r['items'][0]['compare']
    delta=call(tmp_path,name='impact_analysis',paths=['service.py'])['processes']
    row,=delta['items']
    assert row['handler']=='remove' and row['lost_patterns'][0][0]=='file_delete'
    assert row['added_patterns'][0][0]=='rollback' and not delta['tests_executed']


def test_unresolved_call_does_not_inherit_effects(tmp_path):
    setup(tmp_path)
    (tmp_path/'main.py').write_text(API.replace('from service import purge',''),'utf8')
    assert update(tmp_path)==0
    row,=call(tmp_path,'DELETE /books/9')['items']
    assert not row['effects'] and 'no_effect_found' in row['gaps']


def test_nested_handler_does_not_inherit_namesake(tmp_path):
    setup(tmp_path)
    (tmp_path/'main.py').write_text(API+'''
def factory():
    app=FastAPI()
    @app.get("/status")
    async def remove(db):
        db.get(Health,1)
        return True
    return app
''','utf8')
    assert update(tmp_path)==0
    nested,=call(tmp_path,'GET /status')['items']
    assert nested['handler']=='remove' and 'local_declaration' in nested['gaps']
    assert not nested['tests'] and [e['kind'] for e in nested['effects']]==['read']
    assert 'file_delete' in call(tmp_path,'DELETE /books/9',mode='migrate')['items'][0]['compare']
