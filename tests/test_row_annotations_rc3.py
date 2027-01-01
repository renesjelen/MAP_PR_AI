"""RC3 knowledge lab regressions: no silent annotation loss or fuzzy rebind."""
from pathlib import Path
import json
import pytest
from projectmap.freshness import update,verify,sha
from projectmap.row_annotations import LEDGER,load
from projectmap.mcp_server import Graph
from projectmap.workflow import dispatch

MD="docs/PROJECT-MAP.md"
GRAPH=".projectmap/out/graph.json"
MARK="LC02_unique_annotation_keep"
ORIGINAL="src/orders.py";MOVED="src/moved/orders.py";TRAP="other/orders.py"
BODY="def subtotal(x):\n    return x + 1\n"

def put(root,rel,text):
    p=root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,"utf8");return p

def facts(root):return json.loads((root/GRAPH).read_text("utf8"))["row_annotations"]
def ledger(root):return load(root/LEDGER)
def row_edit(root,path,text):
    f=root/MD;lines=f.read_text("utf8").splitlines();k="| "+chr(96)+path+chr(96)+" |"
    indexes=[i for i,line in enumerate(lines) if line.startswith(k)]
    assert len(indexes)==1
    i=indexes[0];lines[i]=lines[i].rsplit("|",2)[0]+"| "+text+" |";f.write_text("\n".join(lines)+"\n","utf8")
def seed(root):
    put(root,ORIGINAL,BODY);put(root,TRAP,"def subtotal(x):\n    return x - 91\n")
    assert update(root)==0
    row_edit(root,ORIGINAL,MARK)
    assert update(root)==0 and verify(root)["ok"]
    assert len(facts(root))==1 and facts(root)[0]["status"]=="bound"
    return facts(root)[0]["id"]
def mcp(root):
    g=Graph(root,root/GRAPH,lazy=True)
    return json.loads(dispatch("project_knowledge",g,{"mode":"annotations"}))
def assert_public(root,status,key,id):
    rows=facts(root);assert len(rows)==1
    r=rows[0];assert r["id"]==id and r["key"]==key and r["text"]==MARK and r["status"]==status
    md=(root/MD).read_text("utf8");assert md.count(MARK)==1
    assert all(MARK not in line for line in md.splitlines() if TRAP in line)
    assert mcp(root)["items"][0]["id"]==id
    assert MARK in (root/".projectmap/out/knowledge-atlas.md").read_text("utf8")

def test_actual_move_rename_exact_rollback_and_repeat(tmp_path):
    root=tmp_path;id=seed(root)
    (root/MOVED).parent.mkdir();(root/ORIGINAL).rename(root/MOVED)
    assert update(root)==0
    assert_public(root,"unresolved",ORIGINAL,id)
    assert "reason: row_removed_or_moved" in (root/MD).read_text("utf8")
    put(root,MOVED,BODY.replace("subtotal(","subtotal_v2("))
    assert update(root)==0;assert_public(root,"unresolved",ORIGINAL,id)
    (root/MOVED).unlink();put(root,ORIGINAL,BODY)
    assert update(root)==0;assert_public(root,"bound",ORIGINAL,id)
    before=[sha(root/x) for x in (MD,GRAPH,LEDGER)]
    assert update(root)==0 and before==[sha(root/x) for x in (MD,GRAPH,LEDGER)]
    assert verify(root)["ok"]

def test_delete_and_same_path_replacement_requires_exact_rollback(tmp_path):
    root=tmp_path;id=seed(root)
    (root/ORIGINAL).unlink()
    assert update(root)==0;assert_public(root,"unresolved",ORIGINAL,id)
    put(root,ORIGINAL,"def subtotal(x):\n    return 99\n")
    assert update(root)==0;assert_public(root,"unresolved",ORIGINAL,id)
    put(root,ORIGINAL,BODY)
    assert update(root)==0;assert_public(root,"bound",ORIGINAL,id)

def test_same_known_identity_body_edit_and_manual_text_edit(tmp_path):
    root=tmp_path;id=seed(root)
    put(root,ORIGINAL,BODY.replace("+ 1","+ 2"));assert update(root)==0
    assert_public(root,"bound",ORIGINAL,id)
    row_edit(root,ORIGINAL,MARK+"_edited")
    assert update(root)==0
    r=facts(root)[0];assert r["id"]==id and r["text"]==MARK+"_edited" and r["status"]=="bound"
    assert len(ledger(root))==1

def test_duplicate_ambiguous_generated_rows_never_bind(tmp_path):
    root=tmp_path;put(root,ORIGINAL,BODY);put(root,TRAP,"def subtotal(x): return 9\n")
    assert update(root)==0
    row_edit(root,ORIGINAL,MARK+"_one")
    p=root/MD;lines=p.read_text("utf8").splitlines();i=next(i for i,l in enumerate(lines) if l.startswith("| "+chr(96)+ORIGINAL+chr(96)+" |"))
    lines.insert(i+1,lines[i].replace(MARK+"_one",MARK+"_two"));p.write_text("\n".join(lines)+"\n","utf8")
    assert update(root)==0
    rows=facts(root);assert len(rows)==2 and len({r["id"] for r in rows})==2
    assert {r["text"] for r in rows}=={MARK+"_one",MARK+"_two"} and all(r["status"]=="unresolved" for r in rows)
    assert update(root)==0 and len(facts(root))==2

def test_scope_revocation_private_ledger_no_native_exposure_and_restore(tmp_path):
    root=tmp_path;id=seed(root)
    cfg=root/".projectmap/config.yaml"
    original=cfg.read_text("utf8") if cfg.exists() else ""
    put(root,".projectmap/config.yaml",'ignore: ["src/orders.py"]\n')
    assert update(root)==0
    assert facts(root)==[] and mcp(root)["items"]==[]
    for rel in (GRAPH,MD,".projectmap/out/map.html",".projectmap/out/knowledge-atlas.md"):
        assert MARK not in (root/rel).read_text("utf8"),rel
    assert len(ledger(root))==1 and ledger(root)[0]["id"]==id and ledger(root)[0]["text"]==MARK
    put(root,".projectmap/config.yaml",original)
    assert update(root)==0;assert_public(root,"bound",ORIGINAL,id)

def test_profile_scope_no_annotation_leak(tmp_path):
    root=tmp_path;id=seed(root)
    pins={p:sha(root/p) for p in (ORIGINAL,TRAP)}
    model={"schema":1,"active":"p","profiles":{"p":{"version":"one","pins":pins}}}
    put(root,".projectmap/release.json",json.dumps(model))
    assert update(root)==0
    assert facts(root)==[] and mcp(root)["items"]==[] # unproven authored prose is private in scoped views
    pins.pop(ORIGINAL);model["profiles"]["p"]["version"]="two"
    put(root,".projectmap/release.json",json.dumps(model));assert update(root)==0
    assert facts(root)==[] and mcp(root)["items"]==[]
    for rel in (GRAPH,MD,".projectmap/out/map.html",".projectmap/out/knowledge-atlas.md"):
        assert MARK not in (root/rel).read_text("utf8"),rel
    assert ledger(root)[0]["id"]==id
    pins[ORIGINAL]=sha(root/ORIGINAL);model["profiles"]["p"]["version"]="three"
    put(root,".projectmap/release.json",json.dumps(model));assert update(root)==0
    assert facts(root)==[] and mcp(root)["items"]==[]
    assert ledger(root)[0]["id"]==id and ledger(root)[0]["text"]==MARK

def test_corrupt_ledger_refuses_without_overwrite(tmp_path):
    root=tmp_path;seed(root);p=root/LEDGER;bad=p.read_text("utf8").replace(MARK,MARK+"bad")
    p.write_text(bad,"utf8")
    assert not verify(root)["ok"]
    with pytest.raises(ValueError):update(root)
    assert p.read_text("utf8")==bad


def test_interrupted_after_private_ledger_publication_recovers_last_complete_then_unresolved(tmp_path):
    import os,subprocess,sys
    from projectmap import primary_update as P
    from projectmap.freshness import HTML,ATLAS,RECEIPT,PRIMARY_PENDING
    root=tmp_path;id=seed(root)
    targets=[GRAPH,MD,HTML,ATLAS,RECEIPT,P.STATE,LEDGER]
    baseline={p:sha(root/p) for p in targets}
    (root/MOVED).parent.mkdir();(root/ORIGINAL).rename(root/MOVED)
    code=("import sys,os\nfrom pathlib import Path\n"
          "from projectmap import primary_update as P,row_annotations as A\n"
          "root=Path(sys.argv[1]);old=P.Publication.write\n"
          "def kill(self,path,text):\n old(self,path,text)\n"
          " if path.relative_to(root).as_posix()==A.LEDGER:os._exit(73)\n"
          "P.Publication.write=kill\nP.update(root)\n")
    proc=subprocess.run([sys.executable,"-B","-X","utf8","-c",code,str(root)],
                        capture_output=True,timeout=60)
    assert proc.returncode==73,(proc.stdout,proc.stderr)
    assert (root/PRIMARY_PENDING).is_file() and not verify(root)["ok"]
    # Recover last complete generation before rebuild, including private fact ledger.
    tx=P.Publication.__new__(P.Publication);tx.root=root;tx.marker=root/PRIMARY_PENDING
    tx.outputs={p:root/p for p in targets}
    assert tx.recover()==0
    assert {p:sha(root/p) for p in targets}==baseline
    assert update(root)==0;assert_public(root,"unresolved",ORIGINAL,id)
    assert len(ledger(root))==1 and verify(root)["ok"]


def test_earlier_proven_digest_after_edit_move_and_rollback(tmp_path):
    root=tmp_path;id=seed(root)
    put(root,ORIGINAL,BODY.replace("+ 1","+ 2"));assert update(root)==0
    assert_public(root,"bound",ORIGINAL,id)
    assert len(ledger(root)[0]["known_hashes"])==2
    (root/MOVED).parent.mkdir();(root/ORIGINAL).rename(root/MOVED)
    assert update(root)==0;assert_public(root,"unresolved",ORIGINAL,id)
    (root/MOVED).unlink();put(root,ORIGINAL,BODY)
    assert update(root)==0;assert_public(root,"bound",ORIGINAL,id)
    assert len(ledger(root)[0]["known_hashes"])==2

@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_unverified_prior_graph_never_binds_old_note_by_key(tmp_path,damage):
    root=tmp_path;put(root,ORIGINAL,BODY);assert update(root)==0
    row_edit(root,ORIGINAL,MARK)
    if damage=="missing": (root/GRAPH).unlink()
    else: (root/GRAPH).write_text("{}","utf8")
    put(root,ORIGINAL,"def subtotal(x):\n    return 'different entity'\n")
    assert update(root)==0 and verify(root)["ok"]
    rows=facts(root);assert len(rows)==1
    assert rows[0]["text"]==MARK and rows[0]["status"]=="unresolved"
    assert not rows[0]["anchor"]["proven"] and rows[0]["known_hashes"]==[]
    assert update(root)==0 and len(facts(root))==1

def test_legacy_private_module_no_native_exposure(tmp_path):
    root=tmp_path;put(root,ORIGINAL,BODY);assert update(root)==0
    path=".projectmap/private-sessions/foo.py"
    p=root/MD;lines=p.read_text("utf8").splitlines()
    i=next(i for i,l in enumerate(lines) if l.startswith("| "+chr(96)+ORIGINAL+chr(96)+" |"))
    lines.insert(i+1,lines[i].replace(ORIGINAL,path).rsplit("|",2)[0]+"| "+MARK+" |")
    p.write_text("\n".join(lines)+"\n","utf8");(root/GRAPH).unlink()
    assert update(root)==0 and verify(root)["ok"]
    assert facts(root)==[] and mcp(root)["items"]==[]
    for rel in (GRAPH,MD,".projectmap/out/map.html",".projectmap/out/knowledge-atlas.md"):
        assert MARK not in (root/rel).read_text("utf8"),rel
        assert path not in (root/rel).read_text("utf8"),rel
    assert len(ledger(root))==1 and ledger(root)[0]["text"]==MARK

def test_explicit_map_rejects_alt_config_and_stale_graph_and_primary(tmp_path):
    from argparse import Namespace
    from projectmap.cli import run_map_command
    root=tmp_path;seed(root);primary=root/MD;graph=root/GRAPH
    output=root/".projectmap/out/explicit.md"
    def call(**kw):
        args=dict(root=str(root),config="",graph="",output="",check=False);args.update(kw)
        return run_map_command(Namespace(**args))
    alt=put(root,"alternate.yaml",'ignore: ["src/orders.py"]\n')
    before=primary.read_bytes()
    with pytest.raises(ValueError,match="alternate --config"):call(config=str(alt))
    assert primary.read_bytes()==before
    # Alternate source file itself is not indexed (YAML config can still count
    # as a project change); seal current map before exercising safe export.
    assert update(root)==0
    with pytest.raises(ValueError):call(graph=str(graph))
    with pytest.raises(ValueError):call(output=str(primary))
    equivalent=put(root,".projectmap/out/alternate.yaml","{}"+chr(10))
    assert call(config=str(equivalent),graph=str(graph),output=str(output))==0
    assert output.read_bytes()==primary.read_bytes()
    output.write_text("owner content","utf8")
    with pytest.raises(ValueError,match="refusing overwrite"):call(output=str(output))
    assert output.read_text("utf8")=="owner content"
    old=put(root,".projectmap/out/old.json",graph.read_text("utf8"))
    put(root,".projectmap/config.yaml",'ignore: ["src/orders.py"]\n')
    with pytest.raises(ValueError,match="canonical graph"):call(graph=str(old),output=str(output))
    with pytest.raises(ValueError,match="stale"):call(graph=str(graph),output=str(output))
    assert output.read_text("utf8")=="owner content"
