"""UI evidence is derived from source and cannot reorder the top three hits."""
from types import SimpleNamespace
import numpy as np
from projectmap.intent import views
from projectmap.hybrid import merge_views, Hybrid
from projectmap.task_tools import digest


def test_merge():
    main = np.array([.1, .2, .8, .9, .7, .3])
    other = np.array([1., .95, .3, .2, .1, .5])
    assert merge_views(main, other).tolist() == [3, 2, 4, 0, 1, 5]
    assert merge_views(main, main).tolist() == [3, 2, 4, 5, 1, 0]
    assert merge_views(main[:2], other[:2]).tolist() == [1, 0]


def test_keys_link_to_another_screen(tmp_path):
    lines = [
        """function board(){ button('exportKey','Выгрузить смету'); }""",
        """function router(){ case 'exportKey': return saveData() }""",
        """function saveData(){ return true }""",
        """function page(){ return '<input id="zoomLevel" title="Масштаб плана">' }""",
        """function paint(){ return $('#zoomLevel') }""",
        """function unused(){ return 0 }""",
    ]
    text = "\n".join(lines)
    (tmp_path/"a.js").write_text(text, encoding="utf8")
    names = ["board","router","saveData","page","paint","unused"]
    nodes = [dict(id=n, label=n, path="a.js", line=i, end_line=i) for i,n in enumerate(names,1)]
    lookup = {n["id"]:n for n in nodes}
    lookup["file:a.js"] = {"text_sha256":digest(text)}
    g = SimpleNamespace(root=tmp_path, nodes=lookup, inc={"saveData":[{"from":"router","rel":"calls","line":2}]})
    info = views(g,nodes,{"a.js"})
    assert "Выгрузить смету" in info["saveData"]
    assert "Масштаб плана" in info["paint"]
    assert "unused" not in info
    assert views(g,nodes,set()) == {}


def test_views_cached_only_for_same_graph(tmp_path, monkeypatch):
    nodes = [{"id":"sym:a::x","label":"x","path":"a","kind":"symbol","line":1}]
    g = SimpleNamespace(root=tmp_path, nodes={"sym:a::x":nodes[0]}, data={"edges":[]}, inc={}, out={})
    fake = SimpleNamespace(vectors=lambda texts: np.ones((len(texts), 2)))
    h = Hybrid(fake, lambda: [], {"a"}, ui=True)
    monkeypatch.setattr(h,"code",lambda graph:[(nodes[0],"test")])
    calls = []
    def extract(graph, items, paths):
        calls.append(1)
        return {"sym:a::x":"caption"}
    monkeypatch.setattr("projectmap.intent.views",extract)
    h.task(g,dict(query="test",mode="baseline"))
    assert not calls
    h.task(g,dict(query="test"))
    h.task(g,dict(query="query"))
    assert len(calls)==1
    g.data={"edges":[]}
    h.task(g,dict(query="test"))
    assert len(calls)==2
