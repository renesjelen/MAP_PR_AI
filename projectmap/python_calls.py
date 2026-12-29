"""Static Python call sites. Bind names by lexical scope, without importing the project.

Only a single unconditional import can prove a cross-file step. Conflicts are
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


@dataclass
class Scope:
    parent: Scope | None
    kind: str
    names: dict[str, Link | str | tuple[Link, ...] | None] = field(default_factory=dict)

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
        self.direct = False

    def body(self, statements):
        for statement in statements:
            self.direct = True
            self.visit(statement)

    def generic_visit(self, node):
        self.direct = False
        super().generic_visit(node)

    def visit_Import(self, node):
        for item in node.names:
            name = item.asname or item.name.split(".")[0]
            self.imported.add(name)
            link = Link(item.name, "", node.lineno, "" if item.asname else item.name)
            self.scope.bind(name, link if self.direct else None)

    def visit_ImportFrom(self, node):
        module = "." * node.level + (node.module or "")
        for item in node.names:
            name = item.asname or item.name
            self.imported.add(name)
            link = Link(module, item.name, node.lineno)
            self.scope.bind(name, link if self.direct else None)

    def nested(self, node, kind):
        outer = self.scope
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
        self.scope = outer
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
