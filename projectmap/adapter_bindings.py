"""Literal HTTP registrations and build dependencies. Rules are data, never Python."""
from __future__ import annotations

import ast
import re
import posixpath
from collections import defaultdict

from .adapters import Adapter
from .graphbuf import file_id, route_id, symbol_id
from .paths import is_test_path
from .freshness import local
from .release import read_json, require

RULES = '.projectmap/adapters.json'
NAME = r'[a-zA-Z_$][\w$]*'
TARGET = re.compile(NAME+r'(?:[.]'+NAME+r')*')
METHODS = {'GET','HEAD','POST','DELETE','PUT','PATCH','OPTIONS'}
LANGS = {'javascript','typescript','tsx','rust','cpp','csharp','python'}


def capture(ctx, node):
    """Use syntax nodes to exclude strings, comments and lambda bodies from matches."""
    lang=ctx.language.id
    if lang not in LANGS:
        return
    args=node.child_by_field_name('arguments')
    head=node.child_by_field_name('function')
    if not args or not head or args.named_child_count!=2:
        return
    literal,handler=args.named_children
    if lang=='csharp' and literal.type=='argument' and literal.named_child_count==1:
        literal=literal.named_children[0]
    if literal.type not in ('string','string_literal'):
        return
    value=ctx.text(literal)
    if len(value)>512 or not re.fullmatch(r'''["']/[^"'\\\s]*["']''',value):
        return
    call=ctx.text(head).strip()
    if lang=='rust' and call.endswith('.route'):
        call='route'
    target=ctx.text(handler).replace('::','.')
    wrap=''
    if lang=='rust' and call=='route':
        match=re.fullmatch(r'(?:axum\.routing\.)?(get|post|put|delete|patch|head|options)\(\s*([\w.]+)\s*\)',target)
        if not match:
            return
        wrap=match[1].upper()
        target=match[2]
    if TARGET.fullmatch(target) and TARGET.fullmatch(call):
        ctx.facts.registrations.append((call,value[1:-1],target,ctx.line_of(node),wrap))


def python_calls(text):
    try:
        tree=ast.parse(text)
    except SyntaxError:
        return
    for node in ast.walk(tree):
        if not isinstance(node,ast.Call) or len(node.args)!=2 or node.keywords:
            continue
        arg,fn=node.args
        if not isinstance(arg,ast.Constant) or not isinstance(arg.value,str) or not arg.value.startswith('/'):
            continue
        if len(arg.value)>512 or any(c.isspace() for c in arg.value):
            continue
        head,target=ast.unparse(node.func),ast.unparse(fn)
        if TARGET.fullmatch(head) and TARGET.fullmatch(target):
            yield head,arg.value,target,node.lineno,''


def rules(root):
    path=local(root,RULES)
    if not path.exists():
        return {}
    require(path.is_file() and path.stat().st_size<=65536,'Недопустимый размер adapters.json')
    doc=read_json(path)
    require(isinstance(doc,dict) and set(doc)=={'schema','routes'} and type(doc['schema']) is int
            and doc['schema']==1 and isinstance(doc['routes'],list) and len(doc['routes'])<=128,
            'Нужна схема adapters.json версии 1')
    result={}
    for rule in doc['routes']:
        require(isinstance(rule,dict) and set(rule)=={'id','language','call','method'}
                and all(isinstance(v,str) for v in rule.values()),'Неверное правило регистрации')
        key=(rule['language'],rule['call'])
        require(key not in result and key[0] in LANGS and TARGET.fullmatch(key[1]) and
                re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,47}',rule['id']) and rule['method'] in METHODS,
                'Неоднозначное или неверное правило adapters.json')
        result[key]=('custom.'+rule['id'],rule['method'])
    return result


def cargo_test_imports(ctx):
    """Match direct integration tests to their own Cargo library, without running Cargo."""
    try:
        import tomllib as tomli
    except ImportError:  # Python 3.10 in the portable distribution
        import tomli
    packages = {}
    for manifest in ctx.paths('Cargo.toml'):
        if posixpath.basename(manifest) != 'Cargo.toml':
            continue
        base = posixpath.dirname(manifest)
        try:
            data = tomli.loads(ctx.text(manifest) or '')
        except (ValueError, RecursionError):
            continue
        package, lib = data.get('package'), data.get('lib', {})
        if not isinstance(package, dict) or not isinstance(lib, dict):
            continue
        if package.get('autotests', True) is not True or (not lib and package.get('autolib') is False):
            continue
        name = lib.get('name', package.get('name'))
        rel = lib.get('path', 'src/lib.rs')
        if not isinstance(name, str) or not isinstance(rel, str) or not rel.endswith('.rs'):
            continue
        name = name.replace('-', '_')
        if not name or ':' in rel or '\\' in rel or posixpath.isabs(rel) or '..' in rel.split('/'):
            continue
        target = posixpath.normpath(posixpath.join(base, rel))
        if target in ctx.facts:
            packages[posixpath.join(base, 'tests')] = (name, target)
    for path, facts in ctx.facts.items():
        key = posixpath.dirname(path)
        if facts.language != 'rust' or key not in packages:
            continue
        name, target = packages[key]
        for imp in facts.imports:
            if imp.module.lstrip(':').partition('::')[0] == name and target != path:
                ctx.edges.add(file_id(path), file_id(target), 'covers', imp.line, how='cargo_use')
                break


def dependencies(ctx):
    """Keep package-level relationships separate from symbol calls."""
    cargo_test_imports(ctx)
    for path,facts in ctx.facts.items():
        parent=posixpath.dirname(path)
        for name,line in facts.modules:
            hit=ctx.resolver.rust_modules.get((path,name))
            if hit:
                ctx.edges.add(file_id(path),file_id(hit),'imports',line,how='rust_mod')
        if not path.lower().endswith(('.csproj','.vcxproj','.fsproj')):
            continue
        import xml.etree.ElementTree as ET
        xml=ctx.text(path) or ''
        if '<!DOCTYPE' in xml or '<!ENTITY' in xml:
            continue
        try:
            project=ET.fromstring(xml)
        except ET.ParseError:
            continue
        for item in project.iter():
            if item.tag.split('}')[-1] not in ('ProjectReference','ClCompile','ClInclude','Compile'):
                continue
            include=item.get('Include','').replace('\\','/')
            key=posixpath.normpath(posixpath.join(parent,include))
            if key!=path and key in ctx.facts:
                ctx.edges.add(file_id(path),file_id(key),'depends_on',how='project_reference')


def run(ctx):
    custom=rules(ctx.root)
    dependencies(ctx)
    added=missing=0
    py=any(lang=='python' for lang,_ in custom)
    for path,facts in ctx.facts.items():
        if is_test_path(path) or facts.language not in LANGS:
            continue
        entries=python_calls(ctx.text(path) or '') if py and facts.language=='python' else facts.registrations
        if not entries:
            continue
        local_symbols=defaultdict(list)
        for sym in facts.symbols:
            if sym.kind in ('function','method'):
                for label in {sym.name,sym.qualname}:
                    local_symbols[label].append(sym)
        for call,url,target,number,wrapped in entries:
            rule=custom.get((facts.language,call))
            if not rule:
                head,_,tail=call.rpartition('.')
                if facts.language=='csharp' and head in ('app','routes','endpoints') and tail.startswith('Map') and tail[3:].upper() in METHODS:
                    rule=('aspnet-minimal',tail[3:].upper())
                elif facts.language=='cpp' and head in ('svr','server') and tail.upper() in METHODS and 'httplib' in (ctx.text(path) or ''):
                    rule=('cpp-httplib',tail.upper())
                elif facts.language=='rust' and wrapped and 'axum' in (ctx.text(path) or ''):
                    rule=('axum',wrapped)
                elif facts.language in ('javascript','typescript','tsx') and head in ('app','router') and tail.upper() in METHODS and any(i.module=='express' for i in facts.imports):
                    rule=('express',tail.upper())
                else:
                    continue
            framework,method=rule
            if wrapped and wrapped!=method:
                missing+=1
                continue
            candidates=local_symbols.get(target,[])
            if len(candidates)!=1:
                missing+=1
                continue
            handler=candidates[0].qualname
            name=route_id(method,url)
            if name in ctx.nodes:
                name+=f' [{path}:{number}:{added}]'
            rid=ctx.add_node(name,'route',f'{method} {url}',path,number,sub=method,
                             handler=handler,framework=framework)
            ctx.edges.add(file_id(path),rid,'declares',number)
            ctx.edges.add(rid,symbol_id(path,handler),'handles',number,how=framework)
            added+=1
    if added or missing:
        ctx.notes.append(f'Регистрации HTTP по правилам: {added}, без однозначного обработчика: {missing}')


ADAPTER=Adapter('bindings','Правила API и зависимости проектов',
                lambda c: local(c.root,RULES).exists() or
                any(f.language in LANGS-{'python'} or p.endswith(('csproj','vcxproj','fsproj'))
                    for p,f in c.facts.items()),run)
