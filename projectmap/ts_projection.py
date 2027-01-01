"""Conservative source-side projection for TypeScript references.

No project code, compiler plugins, tsconfig or external processes are executed.
Only explicitly bound relative named imports/reexports and direct function calls
are considered for the local fallback. Other references remain advisory.
"""
from collections import defaultdict
import hashlib
import json
import posixpath

from . import grammars
from .task_tools import _checked, digest

EXTENSIONS = (".ts", ".tsx", ".mts", ".cts")
TOKEN_TYPES = {"identifier", "property_identifier", "type_identifier", "shorthand_property_identifier",
               "shorthand_property_identifier_pattern", "private_property_identifier"}
DEFINITIONS = {"function_declaration", "generator_function_declaration", "class_declaration",
               "abstract_class_declaration", "interface_declaration", "type_alias_declaration",
               "enum_declaration", "method_definition", "method_signature", "variable_declarator"}


def walk(node):
    stack = [node]
    while stack:
        item = stack.pop()
        yield item
        stack.extend(reversed(item.named_children))


def equal(a, b):
    return b is not None and a.start_byte == b.start_byte and a.end_byte == b.end_byte


def field(node, name):
    return node.child_by_field_name(name)


def codepoint_range(text, row, a, b, encoding):
    lines = text if isinstance(text,list) else text.split("\n")
    codec = {1:"utf8", 2:"utf-16-le", 3:"utf-32-le"}[encoding]
    width = 1 << (encoding-1)
    line=lines[row]
    if line.isascii():
        return row,a,b
    raw = line.encode(codec)
    try:
        return row, len(raw[:a*width].decode(codec)), len(raw[:b*width].decode(codec))
    except UnicodeError:
        return None


class Parsed:
    def __init__(self, path, text, tree):
        self.path, self.text = path, text
        self.raw = text.encode("utf8")
        self.lines = text.split("\n")
        self.tokens = {}
        self.names = defaultdict(list)
        self.calls = []
        self.imports = defaultdict(list)
        self.exports = defaultdict(list)
        self.functions = defaultdict(list)
        base = tree.root_node
        self.bad = base.has_error
        if self.bad:
            return
        for node in walk(base):
            if node.type not in TOKEN_TYPES or node.start_point[0] != node.end_point[0]:
                continue
            row = node.start_point[0]
            key = self.range_for(node)
            if key is None:
                continue
            name = self.name(node)
            parent=node.parent
            role = "reference"
            if parent.type in DEFINITIONS and equal(node,field(parent,"name")):
                role = "definition"
            elif parent.type in ("import_specifier","export_specifier"):
                role = "binding"
            elif parent.type == "call_expression" and equal(node,field(parent,"function")):
                role = "call_syntax"
                self.calls.append((name,key,node))
            self.tokens[key] = (role,node)
            self.names[name].append(node)
        for node in base.named_children:
            declaration = field(node,"declaration") if node.type == "export_statement" else node
            if declaration is not None and declaration.type == "function_declaration":
                name_node=field(declaration,"name")
                if name_node is not None:
                    name=self.name(name_node)
                    self.functions[name].append(name_node)
                    if node.type=="export_statement" and not any(c.type=="default" for c in node.children):
                        self.exports[name].append((None,name))
            if node.type not in ("import_statement","export_statement"):
                continue
            if any(c.type in ("type","default") for c in node.children):
                continue
            source=field(node,"source")
            module=self.module(source) if source is not None else None
            if source is not None and module is None:
                continue
            for spec in walk(node):
                if spec.type not in ("import_specifier","export_specifier") or any(c.type=="type" for c in spec.children):
                    continue
                original=field(spec,"name")
                alias=field(spec,"alias") or original
                if original is None or alias is None or original.type!="identifier" or alias.type!="identifier":
                    continue
                old,new=self.name(original),self.name(alias)
                if spec.type=="import_specifier" and module:
                    self.imports[new].append((module,old,alias))
                elif spec.type=="export_specifier":
                    self.exports[new].append((module,old))

    def name(self,node):
        return self.raw[node.start_byte:node.end_byte].decode("utf8")

    def module(self,node):
        if node.type!="string" or len(node.named_children)!=1 or node.named_children[0].type!="string_fragment":
            return None
        name=self.name(node.named_children[0])
        return name if name.startswith(("./","../")) and "\\" not in name and "\x00" not in name else None

    def unshadowed(self,name,binding):
        # Deliberately refuse assignments, parameters, destructuring and other
        # mentions not in this narrow language subset, even if a real compiler
        # could prove a safe binding. Never fall back to uniqueness by name.
        for node in self.names[name]:
            if equal(node,binding):
                continue
            parent=node.parent
            if parent.type=="call_expression" and equal(node,field(parent,"function")):
                # Optional chaining / dynamic access are not direct calls.
                if any(c.type=="optional_chain" for c in parent.children):
                    return False
                continue
            if parent.type=="export_specifier" and equal(node,field(parent,"name")):
                continue
            return False
        return True

    def range_for(self,node):
        row=node.start_point[0]
        if row!=node.end_point[0]:
            return None
        line=self.lines[row]
        a,b=node.start_point[1],node.end_point[1]
        if line.isascii():
            return row,a,b
        raw=line.encode("utf8")
        return row,len(raw[:a].decode("utf8")),len(raw[:b].decode("utf8"))


class Projection:
    def __init__(self,g):
        self.g=g
        self.paths=sorted(n["path"] for n in g.nodes.values()
                          if n["kind"]=="file" and n.get("path","").endswith(EXTENSIONS))
        self.path_set=set(self.paths)
        self.parsed={}
        self.routes={}
        self.parsers={}
        self.bytes=0
        self.limit=5000
        self.max_bytes=64*1024*1024
        try:
            self.available=grammars.downloaded(g.root)
        except (grammars.GrammarUnavailable,OSError,RuntimeError,AttributeError):
            self.available=set()
        self.symbols=defaultdict(list)
        for n in g.nodes.values():
            if n["kind"]=="symbol":
                self.symbols[n["path"],n["label"],n["line"]].append(n)

    def get(self,path):
        if path in self.parsed:
            return self.parsed[path]
        lang="tsx" if path.endswith(".tsx") else "typescript"
        if path not in self.path_set or lang not in self.available or len(self.parsed)>=self.limit or self.bytes>=self.max_bytes:
            return None
        try:
            text=_checked(self.g,path)
            raw=text.encode("utf8")
            if self.bytes+len(raw)>self.max_bytes:
                return None
            self.bytes+=len(raw)
            if lang not in self.parsers:
                self.parsers[lang]=grammars.parser_for(self.g.root,lang)
            parser=self.parsers[lang]
            parsed=Parsed(path,text,parser.parse(raw))
            self.parsed[path]=None if parsed.bad else parsed
        except (grammars.GrammarUnavailable,OSError,ValueError,UnicodeError,RuntimeError):
            self.parsed[path]=None
        return self.parsed[path]

    def module_path(self,from_path,module):
        stem=posixpath.normpath(posixpath.join(posixpath.dirname(from_path),module))
        if stem.startswith("../") or stem==".." or stem.startswith("/"):
            return None
        choices=[stem] if stem.endswith(EXTENSIONS) else [stem+x for x in EXTENSIONS]+[stem+"/index"+x for x in EXTENSIONS]
        found=[c for c in choices if c in self.path_set]
        return found[0] if len(found)==1 else None

    def definition(self,path,node):
        doc=self.get(path)
        key=doc.range_for(node)
        if key is None:
            return None
        name=doc.name(node)
        candidates=self.symbols[path,name,key[0]+1]
        chosen=[]
        for n in candidates:
            bounds=n.get("span")
            if bounds and bounds[0]<=node.start_byte<node.end_byte<=bounds[1]:
                chosen.append(n)
        if len(chosen)!=1:
            return None
        return {"target":chosen[0]["id"],"target_path":path,"target_text_digest":digest(doc.text),
                "definition_range":list(key),"definition_position_encoding":3}

    def export(self,path,name,seen):
        identity=(path,name)
        if identity in seen or len(seen)>=16:
            return None
        doc=self.get(path)
        if doc is None or len(doc.exports[name])!=1:
            return None
        module,original=doc.exports[name][0]
        if module is not None:
            dest=self.module_path(path,module)
            return self.export(dest,original,seen|{identity}) if dest else None
        matches=doc.functions[original]
        if len(matches)==1 and doc.unshadowed(original,matches[0]):
            return self.definition(path,matches[0])
        return None

    def route(self,path,name,node):
        doc=self.get(path)
        if doc is None or node is None or any(c.type=="optional_chain" for c in node.parent.children):
            return None
        identity=path,name
        if identity in self.routes:
            return self.routes[identity]
        result=None
        if len(doc.imports[name])==1 and not doc.functions[name]:
            module,original,binding=doc.imports[name][0]
            if not doc.unshadowed(name,binding):
                return None
            dest=self.module_path(path,module)
            result=self.export(dest,original,set()) if dest else None
        functions=doc.functions[name]
        if not doc.imports[name] and len(functions)==1 and doc.unshadowed(name,functions[0]):
            result=self.definition(path,functions[0])
        self.routes[identity]=result
        return result

    def role(self,path,key):
        doc=self.get(path)
        if doc is None:
            return "syntax_unavailable", None
        hit=doc.tokens.get(tuple(key))
        return hit or ("not_identifier",None)

    def local(self,paths):
        for path in paths:
            doc=self.get(path)
            if doc is None:
                continue
            for name,key,node in doc.calls:
                target=self.route(path,name,node)
                if target is not None:
                    yield path,key,target

    def coverage(self):
        return {"visible_ts_files":len(self.paths),"parsed":sum(v is not None for v in self.parsed.values()),
                "attempted":len(self.parsed),"byte_budget":self.max_bytes,"bytes_parsed":self.bytes,
                "partial":len(self.parsed)<len(self.paths) or any(v is None for v in self.parsed.values())}


def stable_id(path,source_digest,source_range,target,target_digest):
    data=json.dumps([path,source_digest,list(source_range),target,target_digest],ensure_ascii=False,separators=(",",":"))
    return hashlib.sha256(data.encode("utf8")).hexdigest()
