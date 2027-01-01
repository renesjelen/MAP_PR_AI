"""Explicit Python multi-repository federation with live scope checks.

Trusted local operator provisions manifest and scope. No automatic discovery,
network, execution of source, or cross-repository guesses; unsupported dynamic
calls remain unresolved. Previously delivered bytes cannot be revoked.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import secrets
import sys
from collections import Counter
from pathlib import Path
from .context import tracked_files
from .config import load_config
from .freshness import local, sha
from .graphbuf import MAX_FILE_BYTES


def digest(b):
    return hashlib.sha256(b).hexdigest()


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _lexical(path):
    return Path(os.path.abspath(path))


def _plain_path(path):
    # Reject redirection before reading any source. Path.resolve alone turns
    # a junction into its target and can accidentally authorize a revoked root.
    candidate=_lexical(path)
    for component in reversed((candidate,*candidate.parents)):
        info=component.lstat()
        if component.is_symlink() or getattr(info,'st_file_attributes',0)&0x400:
            raise ValueError('redirected federation path')
    if candidate.resolve(strict=True)!=candidate:
        raise ValueError('redirected federation path')
    return candidate


def _tracked(root):
    return [p for p in tracked_files(root,config=load_config(root)) if p.casefold().endswith('.py')]


def _snapshot(root):
    files={}
    total=0
    for name in sorted(_tracked(root)):
        path=_plain_path(local(root,name))
        with path.open('rb') as stream:raw=stream.read(MAX_FILE_BYTES+1)
        total+=len(raw)
        if len(raw)>MAX_FILE_BYTES or total>32*1024*1024 or len(files)>=2000:
            raise ValueError('federation source bound')
        files[name]=raw
    return files


def _direct_calls(fn):
    """Conservative static scope. Nested scopes and ambiguous bindings are not proofs."""
    a=fn.args
    local_names={n.arg for n in [*a.posonlyargs,*a.args,*a.kwonlyargs]}
    local_names.update(n.arg for n in (a.vararg,a.kwarg) if n)
    calls=[]
    class Walk(ast.NodeVisitor):
        def visit_FunctionDef(self,node):local_names.add(node.name)
        visit_AsyncFunctionDef=visit_FunctionDef
        def visit_ClassDef(self,node):local_names.add(node.name)
        def visit_Lambda(self,node):pass
        def visit_Name(self,node):
            if isinstance(node.ctx,(ast.Store,ast.Del)):local_names.add(node.id)
        def visit_Import(self,node):
            local_names.update(n.asname or n.name.split('.')[0] for n in node.names)
        def visit_ImportFrom(self,node):
            local_names.update(n.asname or n.name for n in node.names)
        def visit_Call(self,node):
            if isinstance(node.func,ast.Name):calls.append(node)
            self.generic_visit(node)
    walk=Walk()
    for stmt in fn.body:walk.visit(stmt)
    return [c for c in calls if c.func.id not in local_names]


def _module_bindings(tree):
    declarations=Counter()
    imports={}
    uncertain=set()
    for part in tree.body:
        if isinstance(part,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            declarations[part.name]+=1
        elif isinstance(part,ast.ImportFrom):
            for name in part.names:
                alias=name.asname or name.name
                if part.level or not part.module or name.name=='*' or alias in imports:
                    uncertain.add(alias)
                else:imports[alias]=(part.module,name.name)
        elif isinstance(part,ast.Import):
            uncertain.update(n.asname or n.name.split('.')[0] for n in part.names)
        else:
            uncertain.update(n.id for n in ast.walk(part) if isinstance(n,ast.Name) and isinstance(n.ctx,(ast.Store,ast.Del)))
    uncertain.update(name for name,v in declarations.items() if v!=1 or name in imports)
    return {k:v for k,v in imports.items() if k not in uncertain and k not in declarations},uncertain


class Federation:
    def __init__(self, manifest, scope):
        self.manifest = _lexical(manifest)
        self.scope = _lexical(scope)
        self.receipts = {}

    def _active(self):
        if _plain_path(self.manifest)!=self.manifest or _plain_path(self.scope)!=self.scope:
            raise ValueError("invalid scope")
        manifest = json.loads(self.manifest.read_text(encoding="utf-8-sig"))
        policy = json.loads(self.scope.read_text(encoding="utf-8-sig"))
        projects = manifest["projects"]
        active = policy["allow"]
        if not isinstance(projects, dict) or not isinstance(active, list) or type(policy["generation"]) is not int:
            raise ValueError("invalid scope")
        if len(active) != len(set(active)) or not set(active) <= set(projects):
            raise ValueError("invalid scope")
        stamp = digest(encode([manifest, policy]).encode())
        return projects, sorted(active), stamp

    def _build(self):
        projects, active, stamp = self._active()
        roots, nodes, calls, revisions, snapshots = {}, {}, [], {}, {}
        # Compare declared lexical roots without probing inactive projects.
        declared={k:_lexical(self.manifest.parent / v['root']) for k,v in projects.items()}
        for project in active:
            if not isinstance(project, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", project):
                raise ValueError("invalid project")
            if sum(value==declared[project] for value in declared.values())!=1:
                raise ValueError('duplicate declared roots')
            root = _plain_path(declared[project])
            if not root.is_dir() or root in roots.values() or any(root in r.parents or r in root.parents for r in roots.values()):
                raise ValueError("overlapping roots")
            roots[project] = root
            src=_snapshot(root)
            snapshots[project]={p:digest(b) for p,b in src.items()}
            rev = digest(encode(snapshots[project]).encode())
            revisions[project] = rev
            for path, raw in src.items():
                tree = ast.parse(raw, filename=path)
                lines = raw.decode("utf-8-sig").splitlines()
                module = path[:-3].replace("/", ".")
                if module.endswith('.__init__'):module=module[:-9]
                names,uncertain=_module_bindings(tree)
                for part in tree.body:
                    if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef)) and part.name not in uncertain:
                        s = part.args
                        minimum = len(s.posonlyargs)+len(s.args)-len(s.defaults)
                        maximum = None if s.vararg else len(s.posonlyargs)+len(s.args)
                        node = {"project_id":project, "revision":rev, "path":path, "symbol":part.name,
                                "line":part.lineno, "source_sha256":digest(raw), "evidence":lines[part.lineno-1],
                                "minimum":minimum,"maximum":maximum,"required_keywords":sum(x is None for x in s.kw_defaults)}
                        nodes[(project,module,part.name)] = node
                for part in tree.body:
                    if not isinstance(part,(ast.FunctionDef,ast.AsyncFunctionDef)) or part.name in uncertain:
                        continue
                    for call in _direct_calls(part):
                        if call.func.id in uncertain:continue
                        imported = names.get(call.func.id, (module,call.func.id))
                        # Only simple positional calls are certified for arity.
                        if call.keywords or any(isinstance(arg, ast.Starred) for arg in call.args):
                            continue
                        bound = projects[project].get("imports",{}).get(imported[0],project) if call.func.id in names else project
                        calls.append(((project,module,part.name),(bound,*imported),call.lineno,
                                      lines[call.lineno-1],len(call.args)))
        edges=[]
        for source,target,line,evidence,arity in calls:
            if target not in nodes or source not in nodes:
                continue
            a,b=nodes[source],nodes[target]
            compatible=b["minimum"]<=arity and (b["maximum"] is None or arity<=b["maximum"]) and not b["required_keywords"]
            edges.append({"from":a,"to":b,"line":line,"evidence":evidence,"arity":arity,"compatible":compatible})
        # Lexical test witnesses transitively invoke an incompatible consumer.
        bad=[]
        for edge in edges:
            if edge["compatible"]:
                continue
            affected={encode(edge["from"])}
            while True:
                more={encode(e["from"]) for e in edges if encode(e["to"]) in affected}
                if more <= affected:
                    break
                affected.update(more)
            witnesses=[json.loads(n) for n in sorted(affected) if json.loads(n)["symbol"].startswith("test_")]
            bad.append({"edge":edge,"dependent_tests":witnesses})
        for project,root in roots.items():
            pinned=snapshots[project]
            if _plain_path(root)!=root:raise ValueError('redirected root')
            if set(_tracked(root))!=set(pinned) or any(sha(local(root,p))!=h for p,h in pinned.items()):
                raise ValueError("snapshot changed during read")
        if self._active()[2]!=stamp:
            raise ValueError("scope changed during read")
        return {"projects":[{"project_id":p,"revision":revisions[p]} for p in active],
                "symbols":list(nodes.values()),"edges":edges,"incompatible":bad},stamp

    def dispatch(self,request):
        try:
            op=request["operation"]
            current=self._active()[2]
            # Expire prior answer handles on any policy/config change.
            self.receipts={k:v for k,v in self.receipts.items() if v[0]==current}
            if op=="read":
                receipt=request.get("receipt")
                if receipt not in self.receipts:
                    return {"ok":False,"error":"not available"}
                result,stamp=self._build()
                if stamp!=current or digest(encode(result).encode())!=self.receipts[receipt][1]:
                    return {"ok":False,"error":"not available"}
                return {"ok":True,"map":result}
            if op not in ("build","export","summary"):
                return {"ok":False,"error":"not available"}
            result,stamp=self._build()
            if op=="summary":
                return {"ok":True,"project_count":len(result["projects"]),"symbols":len(result["symbols"]),"edges":len(result["edges"])}
            token=secrets.token_urlsafe(24)
            # Opaque receipt; never store past content.
            self.receipts[token]=(stamp,digest(encode(result).encode()))
            if len(self.receipts)>128:
                self.receipts.pop(next(iter(self.receipts)))
            return {"ok":True,"receipt":token,"map":result}
        except (OSError,ValueError,TypeError,KeyError,SyntaxError,UnicodeError):
            return {"ok":False,"error":"not available"}


def main():
    if len(sys.argv)!=3:
        raise SystemExit("usage: python -m projectmap.federation MANIFEST SCOPE")
    session=Federation(*sys.argv[1:])
    for line in sys.stdin:
        try:
            reply=session.dispatch(json.loads(line))
        except (TypeError,ValueError):
            reply={"ok":False,"error":"not available"}
        print(encode(reply),flush=True)


if __name__=="__main__":
    main()

