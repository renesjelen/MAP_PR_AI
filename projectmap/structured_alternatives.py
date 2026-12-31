"""Bounded lexical possibilities, never runtime dispatch or exhaustive control flow."""
from __future__ import annotations

import ast
from dataclasses import dataclass

from .graphbuf import symbol_id
from .python_calls import Link, follow

MAX_STMTS = 256
MAX_REFS = 16
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFS = FUNCS + (ast.ClassDef,)


@dataclass(frozen=True)
class Ref:
    name: str
    link: Link | None = None
    tail: str = ""
    witnesses: tuple = ()


@dataclass(frozen=True)
class Container:
    kind: str
    entries: tuple


@dataclass(frozen=True)
class Unknown:
    reason: str


class Limit(ValueError):
    pass


def spelling(node):
    from .python_calls import dotted
    return dotted(node) or ast.unparse(node)


def normalize(selector):
    if not isinstance(selector,str) or not 1 <= len(selector) <= 1024 or any(c in selector for c in "\r\n"):
        raise ValueError("invalid callable expression selector")
    try:
        tree = ast.parse(selector.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError("invalid callable expression selector") from exc
    if sum(1 for _ in ast.walk(tree)) > 128:
        raise ValueError("callable expression selector too complex")
    return spelling(tree.body)


def _merge(*values):
    refs = frozenset().union(*values)
    if len(refs) > MAX_REFS:
        raise Limit("alternative limit")
    return refs


def _witness(ref, node):
    if isinstance(ref, Ref):
        span = (node.lineno, node.end_lineno)
        return Ref(ref.name, ref.link, ref.tail, ref.witnesses + (() if span in ref.witnesses else (span,)))
    if isinstance(ref, Container):
        return Container(ref.kind, tuple((key, frozenset(_witness(value,node) for value in values))
                                         for key, values in ref.entries))
    return ref


_NOT_CONSTANT = object()


def _constant(node):
    # Explicit Python scalar literals only; never evaluate expressions.
    if isinstance(node, ast.Constant) and type(node.value) in (str,int,bool,type(None)):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op,(ast.USub,ast.UAdd)):
        if isinstance(node.operand,ast.Constant) and type(node.operand.value) is int:
            return -node.operand.value if isinstance(node.op,ast.USub) else node.operand.value
    return _NOT_CONSTANT


def _literal_container(node, env):
    if isinstance(node, (ast.Tuple,ast.List)):
        keys = list(range(len(node.elts)))
        elements = node.elts
        kind = "sequence"
    elif isinstance(node, ast.Dict):
        keys = [_constant(key) for key in node.keys]
        elements = node.values
        kind = "mapping"
        if any(key is _NOT_CONSTANT for key in keys) or len(set(keys)) != len(keys):
            return frozenset({Unknown("unsupported_or_duplicate_container_key")})
    else:
        return frozenset({None})
    if not keys or len(keys) > MAX_REFS:
        return frozenset({Unknown("empty_or_oversized_container")})
    entries = []
    for key, element in zip(keys,elements):
        refs = _eval(element,env)
        if (not isinstance(element,(ast.Name,ast.Attribute)) or len(refs)!=1
                or any(not isinstance(ref,Ref) for ref in refs)):
            return frozenset({Unknown("unsupported_dynamic_container_value")})
        entries.append((key,frozenset(_witness(ref,node) for ref in refs)))
    return frozenset({Container(kind,tuple(entries))})


def _select(node, env):
    refs = _eval(node.value,env)
    if len(refs) != 1:
        return frozenset({Unknown("ambiguous_container_binding")})
    container = next(iter(refs))
    if isinstance(container,Unknown):
        return refs
    if not isinstance(container,Container):
        return frozenset({None})
    if isinstance(node.slice,ast.Slice):
        return frozenset({Unknown("unsupported_container_slice")})
    key = _constant(node.slice)
    entries = dict(container.entries)
    if key is _NOT_CONSTANT:
        # All values are finite possible source bindings, but the unknown key/index
        # can also be absent, invalid or of an unsupported type.
        return _merge(*entries.values(),frozenset({Unknown("possible_invalid_or_missing_container_key")}))
    if container.kind == "sequence":
        if type(key) not in (int,bool):
            return frozenset({Unknown("invalid_or_missing_container_key")})
        key = int(key)
        if key < 0:
            key += len(entries)
    if key not in entries:
        return frozenset({Unknown("invalid_or_missing_container_key")})
    return entries[key]


def _eval(node, env):
    if isinstance(node, ast.Name):
        return env.get(node.id, frozenset({None}))
    if isinstance(node, ast.IfExp):
        return _merge(_eval(node.body,env),_eval(node.orelse,env))
    if isinstance(node, (ast.Tuple,ast.List,ast.Dict)):
        return _literal_container(node,env)
    if isinstance(node, ast.Subscript):
        return _select(node,env)
    if isinstance(node, ast.Attribute):
        return _merge(frozenset(Ref(r.name,r.link,".".join(filter(None,(r.tail,node.attr))),r.witnesses)
                                if isinstance(r,Ref) and r.link is not None else None
                                for r in _eval(node.value,env)))
    return frozenset({None})


def _set(env, target, refs, node, safe_container):
    if isinstance(target, ast.Name):
        if any(isinstance(r,Container) for r in refs):
            # Only direct unique literal assignment is supported; aliasing,
            # chained assignment or ambiguous container binding is not proved.
            if (len(refs)!=1 or not isinstance(node.value,(ast.Tuple,ast.List,ast.Dict))
                    or not safe_container(target)):
                env[target.id]=frozenset({Unknown("container_mutation_escape_or_nonunique_binding")})
                return
        env[target.id] = frozenset(_witness(r,node) for r in refs)
    else:
        for x in ast.walk(target):
            if isinstance(x, ast.Name):
                previous=env.get(x.id,frozenset())
                if any(isinstance(v,Container) or isinstance(v,Unknown) and "container" in v.reason for v in previous):
                    env[x.id]=frozenset({Unknown("container_mutation_escape_or_nonunique_binding")})
                else:
                    env[x.id] = frozenset({None})


def _join(a,b):
    return {key:_merge(a.get(key,frozenset({None})),b.get(key,frozenset({None}))) for key in a.keys()|b.keys()}


class _Locals(ast.NodeVisitor):
    def __init__(self):
        self.names = set()
        self.unsupported = False

    def visit_Name(self,node):
        if isinstance(node.ctx,(ast.Store,ast.Del)):
            self.names.add(node.id)

    def visit_Import(self,node):
        self.names.update(x.asname or x.name.split(".")[0] for x in node.names)

    def visit_ImportFrom(self,node):
        self.names.update(x.asname or x.name for x in node.names)

    def visit_FunctionDef(self,node):
        self.names.add(node.name)

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_ClassDef = visit_FunctionDef

    def visit_Lambda(self,node):
        pass

    def visit_Global(self,node):
        self.unsupported = True

    visit_Nonlocal = visit_Global

    def visit_ExceptHandler(self,node):
        if node.name:self.names.add(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self,node):
        if node.name:self.names.add(node.name)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self,node):
        if node.rest:self.names.add(node.rest)
        self.generic_visit(node)


class _Flow:
    def __init__(self, parents, call):
        self.count = 0
        self.call = call
        self.parents = parents
        self.names = {}
        for node in parents:
            if isinstance(node,ast.Name):
                self.names.setdefault(node.id,[]).append(node)
        self.ancestors = set()
        while call in parents:
            call = parents[call]
            self.ancestors.add(call)

    def safe_container(self, target):
        # A conservative source-wide guard: exactly this assignment and direct
        # subscript reads only. Any other visible load/store/escape, even in a
        # different branch or lexical owner, prevents a finite-container claim.
        # This is not a claim about mutation by external/runtime code.
        for occurrence in self.names.get(target.id,()):
            if occurrence is target:
                continue
            if not isinstance(occurrence.ctx,ast.Load):
                return False
            parent = self.parents.get(occurrence)
            if not isinstance(parent,ast.Subscript) or parent.value is not occurrence or not isinstance(parent.ctx,ast.Load):
                return False
            use = self.parents.get(parent)
            if isinstance(use,ast.Call) and use.func is parent:
                continue
            if isinstance(use,(ast.Assign,ast.AnnAssign)) and use.value is parent:
                continue
            return False
        return True

    def suite(self, statements, env, seek=False, module=False):
        for node in statements:
            self.count += 1
            if self.count > MAX_STMTS:
                raise Limit("statement limit")
            if seek and node in self.ancestors:
                if isinstance(node, ast.If):
                    for x in ast.walk(node.test):
                        if isinstance(x, ast.NamedExpr) and isinstance(x.target, ast.Name):
                            env[x.target.id] = frozenset({None})
                    if node.test in self.ancestors or node.test is self.call:
                        return env,True
                    branch = node.body if any(x in self.ancestors for x in node.body) else node.orelse
                    return self.suite(branch,env,True,module)
                # Statement containing the call: do not apply its own assignment.
                if isinstance(node,(ast.Assign,ast.AnnAssign,ast.Return,ast.Expr,ast.Raise)):
                    return env,True
                return {},False
            # A walrus can overwrite a lexical binding; do not retain the old
            # target as a possible current binding through that expression.
            expression = node.test if isinstance(node, ast.If) else node.value if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Expr)) else None
            if expression is not None:
                for x in ast.walk(expression):
                    if isinstance(x, ast.NamedExpr) and isinstance(x.target, ast.Name):
                        env[x.target.id] = frozenset({None})
            if isinstance(node, ast.If):
                a,alive_a=self.suite(node.body,dict(env),False,module)
                b,alive_b=self.suite(node.orelse,dict(env),False,module)
                if not alive_a and not alive_b:return {},False
                env=_join(a,b) if alive_a and alive_b else a if alive_a else b
            elif isinstance(node,ast.Import):
                for alias in node.names:
                    name=alias.asname or alias.name.split(".")[0]
                    env[name]=frozenset({Ref(name,Link(alias.name,"",node.lineno,"" if alias.asname else alias.name))})
            elif isinstance(node,ast.ImportFrom):
                if any(alias.name=="*" for alias in node.names):
                    env={k:frozenset({None}) for k in env}
                else:
                    mod="."*node.level+(node.module or "")
                    for alias in node.names:
                        name=alias.asname or alias.name
                        env[name]=frozenset({Ref(name,Link(mod,alias.name,node.lineno))})
            elif isinstance(node,DEFS):
                # Only module definitions are indexed reliably. Nested definitions
                # may shadow but cannot provide a fabricated graph terminal.
                env[node.name]=frozenset({Ref(node.name) if module else None})
            elif isinstance(node,ast.Assign):
                refs=_eval(node.value,env)
                for target in node.targets:_set(env,target,refs,node,self.safe_container if len(node.targets)==1 else lambda _:False)
            elif isinstance(node,ast.AnnAssign):
                _set(env,node.target,_eval(node.value,env),node,self.safe_container)
            elif isinstance(node,(ast.Return,ast.Raise,ast.Break,ast.Continue)):
                return {},False
            elif isinstance(node,(ast.Expr,ast.Pass,ast.Assert)):
                # Calls/expressions can mutate runtime state. Results remain
                # lexical hypotheses, never claimed exhaustive or executable.
                continue
            else:
                # Unknown control flow or mutation invalidates cached bindings.
                env={k:frozenset({Unknown("container_mutation_escape_or_nonunique_binding")})
                     if any(isinstance(v,Container) or isinstance(v,Unknown) and "container" in v.reason for v in values)
                     else frozenset({None}) for k,values in env.items()}
        return env,not seek


def possibilities(g,sources,path,call,symbols,guard_paths):
    """Return bounded source-proven possible targets and an explicit unknown reason."""
    tree=sources.tree(path)
    parents={child:node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    flow=_Flow(parents,call)
    outer=None
    cursor=call
    while cursor in parents:
        cursor=parents[cursor]
        if isinstance(cursor,(ast.Lambda,ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp)):
            return [],"unsupported_lexical_scope"
        if isinstance(cursor,DEFS):
            outer=cursor
            break
    try:
        if outer is None:
            env,alive=flow.suite(tree.body,{},True,True)
        elif isinstance(outer,FUNCS):
            # A module (including definitions after this function) provides static
            # global candidates; local declarations shadow them before assignment.
            env,alive=flow.suite(tree.body,{},False,True)
            if not alive:return [],"unsupported_module_flow"
            local=_Locals()
            for node in outer.body:local.visit(node)
            if local.unsupported:return [],"unsupported_global_or_nonlocal"
            arguments=outer.args
            names=[a.arg for a in arguments.posonlyargs+arguments.args+arguments.kwonlyargs]
            names += [a.arg for a in (arguments.vararg,arguments.kwarg) if a is not None]
            for name in local.names|set(names):env[name]=frozenset({None})
            env,alive=flow.suite(outer.body,env,True,False)
        else:return [],"unsupported_lexical_scope"
        if not alive:return [],"unsupported_control_flow"
        refs=_eval(call.func,env)
        rows=[]
        unresolved=False
        unknowns=set()
        for ref in sorted(refs,key=repr):
            if isinstance(ref,Unknown):
                unknowns.add(ref.reason)
                continue
            if not isinstance(ref,Ref):
                unresolved=True
                continue
            if ref.link is not None:
                target,via=follow(path,ref.link,ref.tail,sources,symbols)
            else:
                target,via=sources.symbol((path,ref.name)),()
            if target is None:
                unresolved=True
                continue
            identity=symbol_id(target.path,target.qualname)
            node=g.nodes.get(identity)
            if node is None or node["path"]!=target.path or (node.get("line"),node.get("end_line"))!=(target.line,target.end_line):
                unresolved=True
                continue
            hops=[]
            for hop_path,hop_line in via:
                matches=[n for n in ast.walk(sources.tree(hop_path)) if isinstance(n,(ast.Import,ast.ImportFrom)) and n.lineno==hop_line]
                if len(matches)!=1:
                    unresolved=True
                    break
                hops.append({"kind":"explicit_import",**sources.proof(hop_path,hop_line,matches[0].end_lineno)})
            else:
                guards=[{"path":p,"file_text_digest":g.nodes["file:"+p]["text_sha256"],
                         "file_input_digest":g.nodes["file:"+p]["content_sha256"]}
                        for p in guard_paths([p for p,_ in via]+[target.path],sources)
                        if sources.text(p) is not None]
                rows.append({"status":"possible","basis":"static_lexical_source",
                             "bindings":[{"kind":"lexical_assignment",**sources.proof(path,a,b)} for a,b in ref.witnesses],
                             "via":hops,"guards":guards,
                             "to":{"symbol_id":identity,**sources.proof(target.path,target.line,target.end_line)}})
        if unknowns:
            if unresolved:
                unknowns.add("unresolved_or_unavailable_binding")
            return rows,"+".join(sorted(unknowns))
        if not rows and isinstance(call.func,(ast.Call,ast.Subscript,ast.Lambda)):
            return [],"unsupported_dynamic_callable_expression"
        if not rows and isinstance(call.func,ast.Attribute):
            return [],"receiver_binding_unresolved"
        return rows,"unresolved_or_unavailable_binding" if unresolved or not rows else "runtime_selection_not_proven"
    except Limit:
        return [],"alternative_analysis_limit"

