"""Offline adapters for a supplied public fixture. No servers, models or project imports."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile


def need(ok):
    if not ok:
        raise ValueError('Missing, ambiguous or stale input')


def read(path):
    need(path.is_file() and path.stat().st_size<=8_000_000)
    return json.loads(path.read_bytes())


def catalog(dump):
    data=dump.get('result',dump)
    need(not data.get('nextCursor') and isinstance(data.get('tools'),list))
    index={}
    for tool in data['tools']:
        name=tool['name']
        need(isinstance(name,str) and name and name not in index and isinstance(tool['inputSchema'],dict))
        index[name]=tool['inputSchema']
    need(index)
    return index


def discovery(spec):
    """Use actual tools/list exports and explicit operation -> tool mappings."""
    indexes={key:catalog(spec[key]) for key in ('local','external')}
    operations={}
    for op,names in spec['operations'].items():
        operations[op]={}
        for key,index in indexes.items():
            name=names.get(key)
            schema=index.get(name)
            operations[op][key]=dict(name=name,available=schema is not None,
                required=schema.get('required',[]) if schema else None)
    need(operations)
    calls={}
    for label,record in spec.get('calls',{}).items():
        provider=record['provider']
        name=record['name']
        need(name in indexes[provider])
        response=record['response']
        result=response.get('result',response)
        calls[label]=dict(tool=name,provider=provider,
            observed='ERROR' if response.get('error') or result.get('isError') else
                     'CONTENT' if result.get('content') or result.get('structuredContent') else 'UNKNOWN')
    return dict(operations=operations,calls=calls,proves_client_session=False,
                proves_functional_equivalence=False)


def alias(spec, root):
    """Griffe sees only exact, approved Python files on a disposable search path."""
    from griffe import GriffeLoader
    need(root is not None)
    sources=spec['sources']
    need(0<len(sources)<=1500)
    package=spec['package']
    need(package.isidentifier())
    with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
        base=Path(tmp).resolve()
        total=0
        for rel,pin in sources.items():
            parts=rel.split('/')
            need(parts[0]==package and all(part.isidentifier() for part in parts[:-1])
                 and parts[-1].endswith('.py') and parts[-1][:-3].isidentifier())
            path=root/rel
            total+=path.stat().st_size
            need(path.resolve()==path and path.is_file() and total<=32_000_000)
            raw=path.read_bytes()
            need(hashlib.sha256(raw).hexdigest()==pin)
            out=base/rel
            out.parent.mkdir(parents=True,exist_ok=True)
            text=raw.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
            need(hashlib.sha256(text.encode()).hexdigest()==spec['text_digests'][rel])
            with out.open('xb') as stream:
                stream.write(raw)
        loader=GriffeLoader(search_paths=[base],allow_inspection=False,force_inspection=False)
        module=loader.load(package)
        loader.resolve_aliases(external=False)
        targets=[]
        for item in spec['symbols']:
            node=module
            for part in item.split('.'):
                need(part.isidentifier())
                node=node.members[part]
            if node.is_alias:
                node=node.final_target
            rel=Path(node.filepath).resolve().relative_to(base).as_posix()
            need(rel in sources and type(node.lineno) is int)
            targets.append(dict(path=rel,line=node.lineno,file_text_digest=spec['text_digests'][rel]))
        return targets


def semantic(spec,root):
    output=[]
    for record in spec['records']:
        provider=record['provider']
        if provider=='griffe':
            targets=alias(record,root)
        elif provider=='lsp':
            targets=[]
            for loc in record['locations']:
                # Standard Location or LocationLink; zero-based line numbers.
                uri=loc.get('uri') or loc['targetUri']
                path=record['uris'][uri]
                span=loc.get('range') or loc['targetSelectionRange']
                line=span['start']['line']
                need(type(line) is int and line>=0)
                targets.append(dict(path=path,line=line+1,file_text_digest=record['text_digests'][path]))
        else:
            need(provider in ('serena','scip'))
            targets=record['targets']
        output.append(dict(provider=provider,input_digest=record['input_digest'],
                           path=record['path'],line=record['line'],spelling=record['spelling'],targets=targets))
    need(0<len(output)<=64)
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=['semantic','discovery'])
    parser.add_argument('export',type=Path)
    parser.add_argument('--root',type=Path)
    args=parser.parse_args()
    data=read(args.export)
    result=discovery(data) if args.mode=='discovery' else semantic(data,args.root.resolve() if args.root else None)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))
