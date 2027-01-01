"""Static 1C managed-form command and metadata reference evidence.

Only explicit exported metadata XML with its expected namespace, object kind,
path and unique name is used. It is not a 1C runtime observation, and neither
BSL strings nor metadata are executed. Not a complete 1C configuration parser.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath
import hashlib
import re
from xml.parsers.expat import ParserCreate, ExpatError

from .adapters import Adapter, AdapterContext
from .graphbuf import file_id, symbol_id, ui_id
from .lang_bsl import IDENT, mask

MD_NS = 'http://v8.1c.ru/8.3/MDClasses'
FORM_NS = 'http://v8.1c.ru/8.3/xcf/logform'
# BSL manager aliases, export folders, XML object classes.
OBJECTS = [
    (('Справочники','Catalogs'), 'Catalogs','Catalog'),
    (('Документы','Documents'), 'Documents','Document'),
    (('РегистрыСведений','InformationRegisters'), 'InformationRegisters','InformationRegister'),
    (('РегистрыНакопления','AccumulationRegisters'), 'AccumulationRegisters','AccumulationRegister'),
]
MANAGERS = {name.casefold():kind for names,_,kind in OBJECTS for name in names}
FOLDERS = {folder.casefold():kind for _,folder,kind in OBJECTS}
IDENTIFIER = re.compile(IDENT + r'\Z')
MAX_EVIDENCE_PER_FILE = 200


def _xml_events(text, namespace):
    """Return bounded opening/closing records with exact source line and context.

    Expat tracks physical line numbers and namespaces. DTDs/entities are
    forbidden instead of being expanded or fetched.
    """
    if not text or len(text.encode('utf8')) > 1_000_000:
        return None
    parser = ParserCreate(namespace_separator=' ')
    stack, rows = [], []
    def no_dtd(*_):
        raise ValueError('DTD/entities forbidden')
    parser.StartDoctypeDeclHandler = no_dtd
    parser.EntityDeclHandler = no_dtd
    parser.ExternalEntityRefHandler = lambda *_: 0

    def start(name, attrs):
        if len(stack)>=64 or len(rows)>=50000:
            raise ValueError('XML bounds')
        prefix, sep, local = name.rpartition(' ')
        tag=local if sep and prefix==namespace else None
        row=[tag,attrs,parser.CurrentLineNumber,[]]
        stack.append(row)

    def data(text):
        if stack and stack[-1][0] in ('Name','Action'):
            buffer=stack[-1][3]
            if sum(map(len,buffer))+len(text)>512:
                raise ValueError('XML identifier bound')
            buffer.append(text)

    def end(name):
        row=stack.pop()
        if row[0] in ('Name','Action'):
            rows.append((tuple(s[0] for s in stack),row[0], row[2],
                         ''.join(row[3]).strip(), stack[-1][1] if stack else {}))
    parser.StartElementHandler = start
    parser.CharacterDataHandler = data
    parser.EndElementHandler = end
    try:
        # Instrument root names from namespace-aware events; reject nested fake matches.
        parser.Parse(text,True)
    except (ValueError,ExpatError,RecursionError):
        return None
    return rows


def _metadata(path,text):
    p=PurePosixPath(path)
    kind=FOLDERS.get(p.parent.name.casefold())
    if not kind or p.suffix.casefold()!='.xml':
        return None
    rows=_xml_events(text,MD_NS)
    if rows is None:
        return None
    names=[(line, value) for parent,tag,line,value,_ in rows
           if parent==('MetaDataObject',kind,'Properties') and tag=='Name']
    if len(names)!=1:
        return None
    line,value=names[0]
    if not IDENTIFIER.fullmatch(value) or p.stem.casefold()!=value.casefold():
        return None
    return kind,value,line


def _actions(text):
    rows=_xml_events(text,FORM_NS)
    if rows is None:
        return []
    out=[]
    for parent,tag,line,value,attrs in rows:
        if parent!=('Form','Commands','Command') or tag!='Action':
            continue
        command=attrs.get('name','')
        if IDENTIFIER.fullmatch(command) and IDENTIFIER.fullmatch(value):
            out.append((command,value,line))
    return out


def _remember(ctx,path,key,record):
    facts=ctx.nodes[file_id(path)]['analysis']
    rows=facts.setdefault(key,[])
    if len(rows)<MAX_EVIDENCE_PER_FILE:
        rows.append(record)
    else:
        facts[key+'_truncated']=True


# Deliberately narrow BSL proof: explicit local object factory, direct receiver,
# and a subsequent no-argument write in the same straight-line procedure.
# Unsupported joins, dynamic code, aliases and reassignment are not guessed.
FACTORIES = {
    'Catalog': {'createitem','создатьэлемент'},
    'Document': {'createdocument','создатьдокумент'},
    'InformationRegister': {'createrecordset','создатьнаборзаписей'},
    'AccumulationRegister': {'createrecordset','создатьнаборзаписей'},
}
CREATE = re.compile(r'^\s*('+IDENT+r')\s*=\s*('+IDENT+r')\s*\.\s*('+IDENT+r')\s*\.\s*('+IDENT+r')\s*\(\s*\)\s*;\s*$',re.I)
WRITE = re.compile(r'^\s*('+IDENT+r')\s*\.\s*(Write|Записать)\s*\(\s*\)\s*;\s*$',re.I)
PROPERTY = re.compile(r'^\s*('+IDENT+r')\s*\.\s*('+IDENT+r')\s*=\s*([^;()]*)\s*;\s*$',re.I)
CONTROL = re.compile(r'(?<![\w.])(?:if|если|elsif|иначеесли|else|иначе|endif|конецесли|for|для|while|пока|do|цикл|enddo|конеццикла|try|попытка|except|исключение|endtry|конецпопытки|goto|перейти|return|возврат|raise|вызватьисключение|execute|выполнить)\b',re.I)


def write_sites(text, facts):
    if not text:return
    lines=list(mask(text.splitlines()))
    for symbol in facts.symbols:
        body=lines[symbol.line:symbol.end_line-1]
        if any(CONTROL.search(line) or line.lstrip().startswith(('#','~','&')) for line in body):
            # Even a locally plausible receiver in an unsupported branch is not
            # a sufficiently strong witness for this restricted projection.
            continue
        candidate=None
        for num,line in enumerate(body,symbol.line+1):
            if not line.strip():continue
            hit=CREATE.fullmatch(line)
            if hit:
                var,manager,name,method=hit.groups();kind=MANAGERS.get(manager.casefold())
                candidate=(var.casefold(),kind,name,num,method) if kind and method.casefold() in FACTORIES[kind] else None
                continue
            if candidate:
                var,kind,name,created,factory=candidate
                hit=WRITE.fullmatch(line)
                if hit and hit[1].casefold()==var:
                    yield symbol,dict(line=num,factory_line=created,variable=var,kind=kind,name=name,factory=factory,method=hit[2])
                    candidate=None
                    continue
                prop=PROPERTY.fullmatch(line)
                if prop and prop[1].casefold()==var:
                    # No calls or statement separators; property assignment is
                    # not a rebind. Other statements invalidate the witness.
                    continue
            candidate=None

def run(ctx:AdapterContext):
    metadata=defaultdict(list)
    paths=defaultdict(list)
    for path in ctx.facts:
        paths[path.casefold()].append(path)
        # Exact adjacent name/file identity, without inference from arbitrary XML.
        if path.casefold().endswith('.xml') and FOLDERS.get(PurePosixPath(path).parent.name.casefold()):
            text=ctx.text(path)
            hit=_metadata(path,text)
            if hit:
                kind,name,line=hit
                metadata[kind,name.casefold()].append((path,line))
                ctx.nodes[file_id(path)]['analysis']['bsl_metadata']={
                    'kind':kind,'name':name,'line':line,'basis':'export_xml'}
                ctx.nodes[file_id(path)]['analysis']['bsl_source_text_sha256']=hashlib.sha256(text.encode('utf8')).hexdigest()
    for path,facts in ctx.facts.items():
        if path.casefold().endswith('/ext/form.xml'):
            module_path=path[:-4]+'/Module.bsl'
            options=paths[module_path.casefold()]
            text=ctx.text(path)
            actions=_actions(text)
            if actions:
                ctx.nodes[file_id(path)]['analysis']['bsl_source_text_sha256']=hashlib.sha256(text.encode('utf8')).hexdigest()
            for command,handler,line in actions:
                # One declaration in the exact adjacent form module, never a global name match.
                hit=[]
                if len(options)==1:
                    symbols=ctx.facts[options[0]]
                    if symbols.language=='bsl' and not symbols.error:
                        hit=[s for s in symbols.symbols if s.name.casefold()==handler.casefold()]
                action_id=ui_id(path,'command:'+command.casefold())
                if action_id in ctx.nodes:
                    # Multiple declarations of the same command make the source ambiguous;
                    # do not retain a confident binding from an earlier declaration.
                    key_candidates=[k for k in ctx.edges.items if k[0]==action_id and k[2]=='handled_by']
                    for key in key_candidates:
                        del ctx.edges.items[key]
                    ctx.nodes[action_id]['binding_status']='ambiguous'
                    continue
                ctx.add_node(action_id,'ui',command,path,line,sub='bsl_form_command',
                             binding_status='static' if len(hit)==1 else 'ambiguous' if len(hit)>1 or len(options)>1 else 'unresolved',
                             handler_name=handler)
                if len(hit)==1:
                    s=hit[0]
                    target=symbol_id(s.path,s.qualname)
                    if target in ctx.nodes:
                        ctx.edges.add(action_id,target,'handled_by',line,how='bsl_form_xml')
                else:
                    _remember(ctx,path,'bsl_form_unresolved',{'line':line,'command':command,'reason':'not unique' if hit or len(options)>1 else 'no exact form module declaration'})
        if facts.language!='bsl' or facts.error:
            continue
        for call in facts.calls:
            bits=call.qualifier.split('.')
            if len(bits)!=2 or (kind:=MANAGERS.get(bits[0].casefold())) is None:
                continue
            hits=metadata[kind,bits[1].casefold()]
            if len(hits)!=1:
                _remember(ctx,path,'bsl_metadata_unresolved',{'line':call.line,'kind':kind,'name':bits[1],'reason':'ambiguous' if hits else 'missing'})
                continue
            target,line=hits[0]
            owner=symbol_id(path,call.caller)
            if owner not in ctx.nodes:
                continue
            ctx.edges.add(owner,file_id(target),'refers_to',call.line,
                          how='bsl_explicit_metadata',metadata_kind=kind,metadata_line=line)

        witnessed=set()
        for symbol,site in write_sites(ctx.text(path),facts):
            witnessed.add((symbol.qualname.casefold(),site['line']))
            hits=metadata[site['kind'],site['name'].casefold()]
            if len(hits)!=1:
                _remember(ctx,path,'bsl_write_unresolved',{'line':site['line'],'reason':'ambiguous' if hits else 'missing'})
                continue
            target,line=hits[0];owner=symbol_id(path,symbol.qualname)
            if owner not in ctx.nodes:continue
            key=(owner,file_id(target),'writes');record={**site,'metadata_line':line}
            previous=ctx.edges.items.get(key)
            if previous is not None:previous['write_evidence'].append(record)
            ctx.edges.add(owner,file_id(target),'writes',site['line'],how='bsl_static_write',
                          metadata_kind=site['kind'],metadata_line=line,factory_line=site['factory_line'],
                          runtime_observed=False,write_evidence=[record])
        for call in facts.calls:
            if call.callee.casefold() in ('write','записать') and (call.caller.casefold(),call.line) not in witnessed:
                _remember(ctx,path,'bsl_write_unresolved',{'line':call.line,'reason':'no unique straight-line factory binding'})


ADAPTER=Adapter('bsl','1C managed forms and metadata references',
                lambda ctx:any(f.language=='bsl' for f in ctx.facts.values()),run)
