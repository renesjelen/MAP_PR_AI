"""Import structured evidence without executing project files or approving rules."""
import ast
import re
import hashlib
from collections import Counter
import yaml
from .config import private
from .freshness import local

DEFAULTS = {
    'manifest':['docs/project-map/manifest.yaml','docs/project-map/manifest.yml'],
    'inventory':['docs/project-map/stand.yaml','docs/project-map/stand.yml'],
    'map':['docs/PROJECT-MAP.md','PROJECT-MAP.md'],
    'decisions':['docs/DECISIONS.md','DECISIONS.md'],
    'instructions':['AGENTS.md','CLAUDE.md','CONTRIBUTING.md','.github/copilot-instructions.md'],
    'atlas':['docs/project-map/DEPENDENCIES.md'],
}
ID=re.compile(r'[\w.:-]{1,160}\Z')
SECRET=re.compile(r'(?i)(?:bearer\s+\S+|(?:password|passwd|secret|api[_-]?key|token|пароль)\s*[:=]\s*\S+|://[^/\s]+:[^/\s]+@|-----BEGIN [\w ]*PRIVATE KEY)')

def clean(s,length=360):
    if not isinstance(s,str):return ''
    return '[скрыто]' if SECRET.search(s) else ' '.join(s.split())[:length]

def allowed(p):
    return (isinstance(p,str) and 0<len(p)<=500 and not private(p)
            and not any(c in p for c in ('\\',':','\0','\n','\r'))
            and all(a and a not in {'.','..'} and not a.endswith(('.', ' '))
                    and a.lower() not in {'.git','.ssh','.aws','secrets','credentials'}
                    for a in p.split('/')) and not p.lower().endswith(('.pem','.key','.pfx','.p12')))

class Row(dict):
    pass

class Loader(yaml.SafeLoader):
    def compose_node(self,parent,index):
        if self.check_event(yaml.AliasEvent):raise ValueError('YAML aliases')
        self.count=getattr(self,'count',0)+1
        self.depth=getattr(self,'depth',0)+1
        if self.depth>25 or self.count>80000:raise ValueError('YAML limit')
        result=super().compose_node(parent,index)
        self.depth-=1
        return result

def _row(loader,node):
    result=Row()
    result.line=node.start_mark.line+1
    for k,v in loader.construct_pairs(node,deep=True):
        if not isinstance(k,str) or k in result:raise ValueError('duplicate or invalid YAML key')
        result[k]=v
    return result

Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,_row)

def _records(data,key):
    rows=data.get(key,[])
    if not isinstance(rows,list) or len(rows)>15000 or not all(isinstance(r,Row) for r in rows):
        raise ValueError('invalid rows')
    return rows

def _manifest(doc,path,files,ignored,issues):
    if 'nodes' not in doc:raise ValueError('missing nodes')
    items,links,ids=[],[],set()
    for r in _records(doc,'nodes'):
        key=r.get('id')
        if not isinstance(key,str) or not ID.fullmatch(key) or key in ids:raise ValueError('invalid id')
        raw=r.get('path','')
        if not isinstance(raw,str):raise ValueError('invalid path')
        ref=raw.partition('#')[0]
        template=any(c in ref for c in '{}*<>')
        endpoint=ref.startswith('/') and (template or r.get('kind') in ('page','route','endpoint')) and allowed(ref[1:])
        template=template or endpoint
        if ref and not endpoint and (not allowed(ref) or ignored(ref)):
            issues.append(dict(source=path,line=r.line,reason='excluded_path'))
            continue
        tags=r.get('tags',[])
        if not isinstance(tags,list) or not all(isinstance(t,str) for t in tags):raise ValueError('invalid tags')
        ids.add(key)
        state='indexed' if ref in files else 'pattern' if template or not ref else 'unresolved'
        items.append(dict(id=key,kind=clean(r.get('kind'),64) or 'concept',title=clean(r.get('title')) or key,
            tags=[clean(t,90) for t in tags[:32]],auto=r.get('auto') is True,source=path,line=r.line,
            path=clean(raw,500),binding=state,file=ref if state=='indexed' else None))
    for e in _records(doc,'edges'):
        a,b,rel=e.get('from'),e.get('to'),e.get('relation','related')
        if not all(isinstance(x,str) and ID.fullmatch(x) for x in (a,b,rel)):raise ValueError('invalid edge')
        if a not in ids or b not in ids:
            issues.append(dict(source=path,line=e.line,reason='unknown_endpoint'))
            continue
        links.append({'from':a,'to':b,'relation':rel,'source':path,'line':e.line})
    return items,links

def _inventory(root,data,path,ignored):
    if 'items' not in data:raise ValueError('missing items')
    result=[]
    skipped=0
    for r in _records(data,'items'):
        p=r.get('path')
        if not allowed(p) or ignored(p) or re.search('секрет|credential|secret',clean(r.get('kind')),re.I):
            skipped+=1
            continue
        try:
            state='present' if local(root,p).exists() else 'missing'
        except (OSError,ValueError,RuntimeError):
            state='unverified'
        result.append(dict(path=p,status=state,optional=r.get('optional') is True,
            kind=clean(r.get('kind'),80),title=clean(r.get('purpose')),source=path,line=r.line))
    return result,skipped,len(_records(data,'machine'))

def _notes(text,path,role,*,reference_paths=None):
    references={}
    owner=None
    section=False
    fence=None
    records,headings=[],[]
    lines=text.splitlines()
    for i,line in enumerate(lines,1):
        block=re.match(r'^\s*(\x60{3}|~~~)',line)
        if block:
            fence=None if fence==block[1] else fence or block[1]
            continue
        if fence:continue
        h=re.match(r'^(#{1,6})\s+(.+)',line)
        if h:
            level=len(h[1])
            if role=='decisions' and level<=3:
                owner=i if level in (2,3) else None
                if owner:headings.append((i,level,clean(h[2])))
            if level<=2:
                section=bool(re.search(r'инвариант|не ломать|invariants?|\bconstraints\b|обязательные правила',h[2],re.I))
        elif role in ('map','instructions') and section and re.match(r'^[-*]\s+',line):
            guards=list(dict.fromkeys(re.findall(r'\x60([\w./-]*test_\w+(?:\.py)?)\x60',line)))
            records.append(dict(type='invariant',title=clean(line[2:],650),source=path,line=i,
                                guards=[g for g in guards if allowed(g)],enforced=False))
        if reference_paths and not SECRET.search(line):
            at=owner if role=='decisions' else i if records and records[-1]['line']==i else None
            if at:
                for raw in re.findall(r'\x60([^\x60\r\n]{1,400})\x60',line):
                    rel=raw.replace('\\','/').removeprefix('./')
                    if rel in reference_paths and allowed(rel):
                        references.setdefault(at,{}).setdefault(rel,i)
    level=3 if any(l==3 for i,l,t in headings) else 2
    for i,l,title in headings:
        if l!=level and i not in references:continue
        excerpt=''
        for s in lines[i:i+10]:
            if s.startswith(('#','~~~',chr(96)*3)):break
            if s.strip() and not s.startswith('|'):
                excerpt=clean(s,280)
                break
        records.append(dict(type='decision' if l==level else 'document_section',title=title,source=path,
                            line=i,excerpt=excerpt,enforced=False))
    if reference_paths is not None:
        return [dict(row,references=references[row['line']]) for row in records if row['line'] in references]
    return records

def _groups(text):
    """Only parse literal prefix/name pairs, without importing the module."""
    for node in ast.parse(text).body:
        if isinstance(node,ast.AnnAssign):target=node.target
        elif isinstance(node,ast.Assign) and len(node.targets)==1:target=node.targets[0]
        else:continue
        if getattr(target,'id','')!='SUBSYSTEMS':continue
        pairs=ast.literal_eval(node.value)
        if not isinstance(pairs,(tuple,list)) or not pairs or len(pairs)>500:break
        names={}
        for pair in pairs:
            if not isinstance(pair,(tuple,list)) or len(pair)!=2:break
            k,v=pair
            if not allowed(k) or not clean(v,90) or k in names:break
            names[k]=clean(v,90)
        if len(names)==len(pairs):return names
    raise ValueError('unsupported group definitions')

def _commands(text,source,files):
    """Treat a short documented invocation as a hint only if its target is present."""
    result=[]
    seen=set()
    for i,line in enumerate(text.splitlines(),1):
        for candidate in re.findall(r'\x60([^\x60\r\n]{3,170})\x60',line):
            cmd=candidate.strip().replace('\\','/')
            mod=re.fullmatch(r'python(?:3)? -m ([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*)(?: (all|api|worker|run|serve|test|check))?',cmd)
            script=re.fullmatch(r'(?:python(?:3)? )?((?:scripts|tools|bin)/[\w/-]+\.(py|ps1|sh))',cmd)
            if mod:
                file=mod[1].replace('.','/')+'.py'
                if file not in files:file=file[:-3]+'/__main__.py'
            elif script:
                file=script[1]
                if not re.match(r'^(?:start|run|serve|check|test|verify|validate|index_doctor)(?:[_.-]|$)',file.rsplit('/',1)[1]):
                    continue
            else:continue
            if file not in files or cmd in seen:continue
            seen.add(cmd)
            kind='check' if re.search(r'(?:check|doctor|test|verify|validate)',cmd) else 'run'
            result.append(dict(command=cmd,source=source,line=i,target=file,cwd='.',kind=kind,
                               origin='document',verified=False))
    return result[:40]


def collect(root,cfg,paths,*,reference_paths=None):
    from .scope import config as scoped_config
    cfg=scoped_config(root,cfg)
    files=set(paths)
    settings=getattr(cfg,'knowledge',{})
    sources,issues=[],[]
    result=dict(sources=sources,issues=issues,concepts=[],links=[],inventory=[],notes=[],groups={},
                skipped_inventory=0,machine_unverified=0,commands=[])
    if settings.get('enabled',True) is False:
        result['disabled']=True
        return result
    locations={k:list(v) for k,v in DEFAULTS.items()}
    locations['instructions'].extend(sorted(p for p in files if p.startswith(('.cursor/rules/','.github/instructions/')) and p.endswith(('.md','.mdc')))[:50])
    locations['map']=list(dict.fromkeys(locations['map']+list(cfg.map_files)))
    locations['groups']=sorted(p for p in files if p.endswith('/project_index/graph.py') or p=='project_index/graph.py')
    for role,choices in locations.items():
        explicit=role in settings
        if explicit:choices=[settings[role]]
        loaded=False
        for p in choices:
            if not allowed(p) or cfg.is_ignored(p) or p not in files:
                if explicit:issues.append(dict(source=role,reason='unavailable_or_excluded'))
                continue
            if role in ('manifest','inventory','groups') and loaded:
                issues.append(dict(source=p,reason='additional_source_not_selected'))
                continue
            try:
                f=local(root,p)
                if f.stat().st_size>4000000:raise ValueError('size')
                raw=f.read_bytes()
                if len(raw)>4000000:raise ValueError('size')
                text=raw.decode('utf-8-sig')
                if role in ('manifest','inventory'):
                    data=yaml.load(text,Loader=Loader)
                    if not isinstance(data,Row):raise ValueError('bad format')
                    if role=='manifest':
                        result['concepts'],result['links']=_manifest(data,p,files,cfg.is_ignored,issues)
                    else:
                        result['inventory'],result['skipped_inventory'],result['machine_unverified']=_inventory(root,data,p,cfg.is_ignored)
                elif role=='groups':
                    if cfg.groups:continue
                    names=_groups(text)
                    names.update({n:n for n in files if '/' not in n and allowed(n)})
                    result['groups']=names
                else:
                    result['notes'].extend(_notes(text,p,role,reference_paths=reference_paths))
                    if role in ('map','instructions'):
                        result['commands'].extend(_commands(text,p,files))
                sources.append(dict(role=role,path=p,sha256=hashlib.sha256(raw).hexdigest()))
                loaded=True
            except (ValueError,TypeError,SyntaxError,RecursionError,RuntimeError,OverflowError,OSError,yaml.YAMLError):
                issues.append(dict(source=p,reason='invalid_or_oversized'))
    return result

def summary(data):
    counts=Counter(r['type'] for r in data['notes'])
    inventory=data['inventory']
    return dict(enabled=not data.get('disabled'),sources=[dict(role=r['role'],path=r['path']) for r in data['sources']],
        concepts=len(data['concepts']),auto=sum(r['auto'] for r in data['concepts']),
        unresolved=sum(r['binding']=='unresolved' for r in data['concepts']),links=len(data['links']),
        decisions=counts['decision'],invariants=counts['invariant'],inventory=len(inventory),
        missing_required=sum(r['status']=='missing' and not r['optional'] for r in inventory),
        command_hints=len(data.get('commands',[])),unverified_machine=data['machine_unverified'],skipped_inventory=data['skipped_inventory'],
        issues=len(data['issues']),warnings=data['issues'][:5],enforced=False,
        advice='Сверьте документы и исходники. Записи из документов не утверждаются автоматически.')

def attach(graph,data):
    if not data['sources'] and not data['issues']:return
    graph['knowledge']=data
    for r in data['concepts']:
        nid='manifest:'+r['id']
        graph['nodes'].append(dict(id=nid,kind='manifest',label=r['title'],sub=r['kind'],path=r['file'] or '',
                            source=r['source'],source_line=r['line'],tags=r['tags'],auto=r['auto'],layer='meaning'))
        if r['file']:
            graph['edges'].append({'from':nid,'to':'file:'+r['file'],'rel':'m:documented_in',
                                   'source':r['source'],'line':r['line'],'n':1})
    for r in data['links']:
        graph['edges'].append({'from':'manifest:'+r['from'],'to':'manifest:'+r['to'],'rel':'m:'+r['relation'],
                               'line':r['line'],'source':r['source'],'n':1})
    graph['edges'].sort(key=lambda e:(e['from'],e['to'],e['rel']))
    graph['notes'].append('Документы проекта. Понятий %s, связей %s, замечаний %s' %
                          (len(data['concepts']),len(data['links']),len(data['issues'])))
