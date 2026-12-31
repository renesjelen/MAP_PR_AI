"""Static Python call sites. Bind names by lexical scope, without importing the project.

Only a unique import preceding a call on its branch can prove a step. Conflicts are
deliberately sticky. Exact imports take precedence over name-based graph guesses.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

from .model import FileFacts, Symbol


@dataclass(frozen=True)
class Link:
    module: str
    member: str
    line: int
    # For "import a.b", a call must start with a.b, not just b.
    prefix: str = ""


@dataclass(frozen=True)
class BranchImport:
    """A function-local binding restricted to one straight-line arm of an if."""
    link: Link
    end: int


@dataclass
class Scope:
    parent: Scope | None
    kind: str
    names: dict[str, Link | BranchImport | str | tuple[Link, ...] | None] = field(default_factory=dict)

    def bind(self, name, value=None):
        previous = self.names.get(name)
        if isinstance(value, Link) and value.prefix and previous:
            choices = previous if isinstance(previous, tuple) else (previous,)
            if all(isinstance(item, Link) and item.prefix for item in choices):
                self.names[name] = choices + (value,)
                return
        self.names[name] = value if name not in self.names else None

    def lookup(self, query, line):
        name = query.partition(".")[0]
        scope = self
        while scope:
            if "*" in scope.names:
                return None
            if name in scope.names:
                value = scope.names[name]
                if scope.kind == "module" and value in ("function", "class"):
                    return "local"
                if isinstance(value, BranchImport):
                    # An import may be skipped on every other path. Never export
                    # it to a nested function or a call after the branch join.
                    if scope is self and value.link.line < line <= value.end:
                        return value.link
                    return None
                if isinstance(value, tuple):
                    found = [v for v in value if query.startswith(v.prefix + ".") and v.line < line]
                    return max(found, key=lambda v: len(v.prefix), default=None)
                return value if isinstance(value, Link) and value.line < line else None
            scope = scope.parent
        return "absent"


@dataclass
class Bindings:
    exports: dict
    sites: dict
    classes: dict


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return ""


class Collector(ast.NodeVisitor):
    """Retain compact bindings, not the AST. Ignore implicit class closure in methods."""
    def __init__(self):
        self.scope = Scope(None, "module")
        self.imported = set()
        self.pending = []
        self.classes = {}
        self.arm_end = None
        self.direct = False

    def body(self, statements):
        for statement in statements:
            self.direct = True
            self.visit(statement)

    def generic_visit(self, node):
        self.direct = False
        super().generic_visit(node)

    def visit_If(self, node):
        if self.scope.kind != "function" or not self.direct:
            return self.generic_visit(node)
        outer = self.arm_end
        self.direct = False
        self.visit(node.test)
        for statements in (node.body, node.orelse):
            if statements:
                self.arm_end = statements[-1].end_lineno
                self.body(statements)
        self.arm_end = outer
        self.direct = False

    def imported_name(self, name, link):
        self.imported.add(name)
        if not self.direct:
            self.scope.bind(name)
        elif self.arm_end is not None:
            self.scope.bind(name, BranchImport(link, self.arm_end))
        else:
            self.scope.bind(name, link)

    def visit_Import(self, node):
        for item in node.names:
            name = item.asname or item.name.split(".")[0]
            self.imported_name(name, Link(item.name, "", node.lineno, "" if item.asname else item.name))

    def visit_ImportFrom(self, node):
        module = "." * node.level + (node.module or "")
        for item in node.names:
            name = item.asname or item.name
            self.imported_name(name, Link(module, item.name, node.lineno))

    def nested(self, node, kind):
        outer, outer_arm = self.scope, self.arm_end
        self.arm_end = None
        is_class = kind == "class"
        if kind != "lambda":
            outer.bind(node.name, kind if self.direct else None)
        self.direct = False
        # Defaults, decorators, bases and annotations execute outside the body.
        for child in ast.iter_child_nodes(node):
            if child is not node.body and not isinstance(child, ast.stmt):
                self.visit(child)
        parent = outer.parent if outer.kind == "class" else outer
        self.scope = Scope(parent, kind)
        if is_class:
            if outer.kind == "module":
                self.classes[node.name] = self.scope.names
        else:
            for arg in ast.iter_child_nodes(node.args):
                if isinstance(arg, ast.arg):
                    self.scope.bind(arg.arg)
        if kind == "lambda":
            self.visit(node.body)
        else:
            self.body(node.body)
        self.scope, self.arm_end = outer, outer_arm
        self.direct = False

    def visit_ClassDef(self, node):
        self.nested(node, "class")

    def visit_FunctionDef(self, node):
        self.nested(node, "function")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self.nested(node, "lambda")

    def visit_ListComp(self, node):
        outer = self.scope
        self.scope = Scope(outer.parent if outer.kind == "class" else outer, "comprehension")
        self.generic_visit(node)
        self.scope = outer

    visit_DictComp = visit_SetComp = visit_GeneratorExp = visit_ListComp

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.scope.bind(node.id)

    def visit_Attribute(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            name = dotted(node)
            if name:
                self.scope.bind(name.partition(".")[0])
        self.generic_visit(node)

    def visit_NamedExpr(self, node):
        scope = self.scope
        while scope.kind == "comprehension":
            scope = scope.parent
        scope.bind(node.target.id)
        self.visit(node.value)

    def visit_ExceptHandler(self, node):
        if node.name:
            self.scope.bind(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        if node.name:
            self.scope.bind(node.name)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node):
        if node.rest:
            self.scope.bind(node.rest)
        self.generic_visit(node)

    def visit_Global(self, node):
        for name in node.names:
            self.scope.bind(name)
            parent = self.scope.parent
            while parent:
                parent.bind(name)
                parent = parent.parent

    visit_Nonlocal = visit_Global

    def visit_Call(self, node):
        query = dotted(node.func)
        if query:
            self.pending.append((node.lineno, query, self.scope))
        self.generic_visit(node)


def collect(tree):
    visitor = Collector()
    visitor.body(tree.body)
    sites = {}
    for line, query, scope in visitor.pending:
        name = query.partition(".")[0]
        imported = name in visitor.imported
        if not imported and "." in query:
            continue
        key = (line, query)
        link = scope.lookup(query, line)
        # Keep the ordinary resolver for module definitions. A parameter or a
        # variable called as a function has no reliable name-only destination.
        if link == "local" or (link == "absent" and not imported):
            continue
        if link == "absent":
            link = None
        # A line and spelling must identify a single binding, even inside a lambda.
        sites[key] = link if sites.get(key, link) == link else None
    return Bindings(visitor.scope.names, sites, visitor.classes)


def module_candidates(path, module, files):
    """Use project and src layouts. Never guess a package by basename."""
    rest = module.lstrip(".")
    level = len(module) - len(rest)
    tail = rest.replace(".", "/")
    if level:
        parents = path.split("/")[:-1]
        if level > len(parents):
            return []
        stems = ["/".join(parents[:len(parents)+1-level] + ([tail] if tail else []))]
    else:
        stems = [tail, "src/" + tail]
    return [stem + ext for stem in stems for ext in (".py", "/__init__.py") if stem + ext in files]


def module_path(path, module, files):
    hits = module_candidates(path, module, files)
    return hits[0] if len(hits) == 1 else None


def follow(path: str, link: Link, tail: str, facts: dict[str, FileFacts],
           symbols: dict[tuple[str, str], Symbol]):
    """Follow explicit re-exports, bounding depth and refusing cycles or competing writes."""
    via = []
    visited = set()
    for _ in range(16):
        step = (path, link.line)
        if step in visited:
            break
        visited.add(step)
        via.append(step)
        if link.prefix and "." in link.prefix:
            suffix = link.prefix.split(".", 1)[1] + "."
            if not tail.startswith(suffix):
                break
            tail = tail[len(suffix):]
        dest = module_path(path, link.module, facts)
        if link.member:
            # "from pkg import child" may select a declared export or a submodule.
            child = link.module + ("" if link.module.endswith(".") else ".") + link.member
            if dest is None:
                # A namespace package has no __init__.py. Do not ignore a collision.
                if module_candidates(path, link.module, facts):
                    break
                dest = module_path(path, child, facts)
            else:
                data = facts[dest].bindings
                if data is None or "*" in data.exports:
                    break
                direct_child = (dest == path and link.module == "." and
                                data.exports.get(link.member) == link)
                if dest.endswith("/__init__.py") and (link.member not in data.exports or direct_child):
                    if "__getattr__" in data.exports:
                        break
                    dest = module_path(path, child, facts)
                else:
                    tail = link.member + ("." + tail if tail else "")
        if not dest or not tail:
            break
        data = facts[dest].bindings
        if data is None or "*" in data.exports:
            break
        name, _, rest = tail.partition(".")
        export = data.exports.get(name)
        if isinstance(export, Link):
            path, link, tail = dest, export, rest
            continue
        if rest:
            if export != "class" or data.classes.get(name, {}).get(rest) != "function":
                break
        elif export not in ("function", "class"):
            break
        symbol = symbols.get((dest, tail))
        if symbol:
            return symbol, tuple(via)
        break
    return None, ()

def call_occurrences(text, number, spelling):
    """Exact terminal identifier ranges; AST byte offsets, 0-based half-open."""
    lines = text.split("\n")
    found = []
    for node in ast.walk(ast.parse(text)):
        if not isinstance(node, ast.Call) or node.lineno != number or dotted(node.func) != spelling:
            continue
        row = node.func.end_lineno - 1
        end = node.func.end_col_offset
        word = spelling.rsplit(".", 1)[-1].encode("utf8")
        start = end - len(word)
        raw = lines[row].encode("utf8")
        if start < 0 or raw[start:end] != word:
            continue
        a, b = raw[:start].decode("utf8"), raw[:end].decode("utf8")
        found.append({"utf8": [row, start, end],
                      "utf16": [row, len(a.encode("utf-16-le"))//2, len(b.encode("utf-16-le"))//2],
                      "codepoint": [row, len(a), len(b)]})
    return sorted(found, key=lambda x: x["utf16"])

def direct_local_definition(tree, line, spelling):
    """Narrow static lexical proof for one top-level plain-function call.

    No branch joins, assignment, alias, import, nested callable, decoration,
    dynamic lookup or constructor inference.  This is source binding, not a
    claim that executing arbitrary Python cannot replace a module attribute.
    Do not persist these records in the fact cache.
    """
    if not isinstance(spelling, str) or not spelling.isidentifier():
        return None
    # Deliberately tiny module subset: no import-time code except a docstring
    # and direct plain function definitions with inert signatures.
    statements = list(tree.body)
    if statements and isinstance(statements[0], ast.Expr) and isinstance(statements[0].value, ast.Constant) and isinstance(statements[0].value.value, str):
        statements.pop(0)
    if not statements or any(type(n) is not ast.FunctionDef for n in statements):
        return None
    definitions = {n.name: n for n in statements}
    if len(definitions) != len(statements) or spelling not in definitions:
        return None
    # The existing Collector supplies sticky lexical shadow/refusal checks.
    # Limit the AST subset further: not a general reaching-definitions parser.
    allowed = (ast.Return, ast.Expr, ast.Pass, ast.Constant, ast.Name,
               ast.Load, ast.Call, ast.BinOp, ast.Add, ast.Sub, ast.Mult,
               ast.UnaryOp, ast.UAdd, ast.USub)
    owners = []
    for fn in statements:
        args = fn.args
        if (fn.decorator_list or fn.returns is not None or fn.type_comment or
                getattr(fn, "type_params", ()) or args.defaults or
                any(x is not None for x in args.kw_defaults) or
                args.vararg is not None or args.kwarg is not None):
            return None
        parameters = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        if any(p.annotation is not None or p.type_comment or p.arg in definitions for p in parameters):
            return None
        param_names = {p.arg for p in parameters}
        for stmt in fn.body:
            parents = {child: parent for parent in ast.walk(stmt) for child in ast.iter_child_nodes(parent)}
            for n in ast.walk(stmt):
                if type(n) not in allowed:
                    return None
                if isinstance(n, ast.Call):
                    if type(n.func) is not ast.Name or n.func.id not in definitions or n.keywords:
                        return None
                    if n.lineno == line and n.func.id == spelling:
                        owners.append(fn)
                elif isinstance(n, ast.Name):
                    if n.id in definitions:
                        parent = parents.get(n)
                        if type(parent) is not ast.Call or parent.func is not n:
                            return None
                    elif n.id not in param_names:
                        return None
    if len(owners) != 1:
        return None
    owner, target = owners[0], definitions[spelling]
    if owner is target or target.end_lineno >= owner.lineno or not owner.lineno < line <= owner.end_lineno:
        return None
    collector = Collector()
    collector.body(tree.body)
    local = [scope.lookup(spelling, line) for number, name, scope in collector.pending
             if number == line and name == spelling]
    if local != ["local"] or collector.scope.names.get(spelling) != "function":
        return None
    return {"owner": owner.name, "owner_span": [owner.lineno, owner.end_lineno],
            "target": target.name, "target_span": [target.lineno, target.end_lineno]}

