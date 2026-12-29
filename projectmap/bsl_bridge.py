"""Read-only local Atlas / Serena bridge. Indexing and the map server never open connections."""
from __future__ import annotations

import http.client
import json
import re
from .observations import check_pins,load,location,save
from .release import require,strict_object

TOOLS={'atlas':'get_object_details','serena':'get_symbols_overview'}
MAX_REPLY=2*1024*1024
IDENT=re.compile(r'[^\W\d]\w*')


class LocalMCP:
    """Small Streamable HTTP client for local JSON/SSE endpoints at /mcp."""
    def __init__(self,port):
        require(type(port) is int and 1<=port<=65535,'Неверный порт MCP')
        self.port=port
        self.session=None
        self.version='2025-06-18'
        self.seq=0

    def send(self,method,params,notify=False):
        self.seq+=1
        data=dict(jsonrpc='2.0',method=method,params=params)
        if not notify:
            data['id']=self.seq
        headers={'Content-Type':'application/json','Accept':'application/json, text/event-stream'}
        if self.session:
            headers['Mcp-Session-Id']=self.session
        if method!='initialize':
            headers['MCP-Protocol-Version']=self.version
        conn=http.client.HTTPConnection('127.0.0.1',self.port,timeout=12)
        try:
            conn.request('POST','/mcp',json.dumps(data).encode(),headers)
            response=conn.getresponse()
            require(response.status in (200,202,204),f'MCP {self.port}: HTTP {response.status}')
            if method=='initialize':
                self.session=response.getheader('Mcp-Session-Id')
            if notify:
                return None
            if 'text/event-stream' in response.getheader('Content-Type',''):
                pending=[]
                left=MAX_REPLY
                while left>0:
                    row=response.readline(left+1)
                    left-=len(row)
                    require(left>=0,'Слишком большой ответ MCP')
                    if row.startswith(b'data:'):
                        pending.append(row[5:].strip())
                    if not row.strip() and pending:
                        msg=json.loads(b'\n'.join(pending),object_pairs_hook=strict_object)
                        pending=[]
                        if isinstance(msg,dict) and msg.get('id')==self.seq:
                            break
                    if not row:
                        raise ValueError('Ответ MCP оборван')
                else:
                    raise ValueError('В потоке нет ответа MCP')
            else:
                body=response.read(MAX_REPLY+1)
                require(len(body)<=MAX_REPLY,'Слишком большой ответ MCP')
                msg=json.loads(body,object_pairs_hook=strict_object)
            require(isinstance(msg,dict) and msg.get('jsonrpc')=='2.0' and msg.get('id')==self.seq
                    and 'error' not in msg and isinstance(msg.get('result'),dict),
                    f'MCP {self.port}: сбой {method}')
            return msg['result']
        except http.client.HTTPException as exc:
            raise ValueError('Ошибка локального транспорта MCP') from exc
        finally:
            conn.close()

    def connect(self,tool):
        result=self.send('initialize',dict(protocolVersion=self.version,capabilities={},
                                          clientInfo=dict(name='projectmap',version='0.8.0')))
        self.version=result.get('protocolVersion')
        require(self.version in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25'),
                'Неподдерживаемая версия HTTP MCP')
        self.send('notifications/initialized',{},notify=True)
        args={}
        for _ in range(10):
            page=self.send('tools/list',args)
            for info in page.get('tools',[]):
                if info.get('name')==tool:
                    return info['inputSchema']
            if not page.get('nextCursor'):
                break
            args={'cursor':page['nextCursor']}
        raise ValueError('Нет MCP-инструмента '+tool)

    def call(self,tool,args):
        require(tool in TOOLS.values(),'Недоступный метод MCP')
        result=self.send('tools/call',dict(name=tool,arguments=args))
        require(not result.get('isError'),'Ошибка инструмента '+tool)
        if result.get('structuredContent') is not None:
            return result['structuredContent']
        parts=[p.get('text','') for p in result.get('content',[]) if p.get('type')=='text']
        require(parts,'Нет данных от '+tool)
        try:
            return json.loads('\n'.join(parts))
        except ValueError:
            return '\n'.join(parts)


def identifiers(value):
    """Match identifiers only. No raw MCP text or code is written to the project."""
    if isinstance(value,dict):
        for k,v in value.items():
            if k.casefold() not in ('text','code','source','body','description','doc','documentation','snippet'):
                yield from identifiers(v)
    elif isinstance(value,list):
        for v in value:
            yield from identifiers(v)
    elif isinstance(value,str):
        yield from (m.group().casefold() for m in IDENT.finditer(value))


def names_for(g,path):
    require(path.lower().endswith(('.bsl','.os')) and 'file:'+path in g.nodes,'Требуется индексированный модуль BSL')
    names={g.nodes[e['to']]['label'] for e in g.out.get('file:'+path,[]) if e['rel']=='defines'
           and g.nodes[e['to']].get('lang')=='bsl'}
    require(names,'В модуле нет распознанных процедур или функций')
    return names


def snapshot(g,plan_name,capture,ports,client=LocalMCP):
    plan=load(g.root,plan_name,'bsl-plan')
    require(not location(g.root,capture).exists(),'Такая запись уже есть')
    modules=plan.get('modules')
    require(isinstance(modules,list) and 0<len(modules)<=100,'Нужно от 1 до 100 модулей')
    pins={}
    for m in modules:
        require(isinstance(m,dict) and set(m)=={'path','atlas','serena'} and isinstance(m['path'],str)
                and m['path'] not in pins,'Неверный или повторный модуль')
        path=m['path']
        names_for(g,path)
        pins[path]=g.nodes['file:'+path]['content_sha256']
        for who in TOOLS:
            args=m[who]
            require(isinstance(args,dict) and args and all(isinstance(v,(bool,str,int)) for v in args.values())
                    and len(json.dumps(args))<=8192,'Неверные параметры '+who)
        require(m['serena'].get('relative_path')==path,'Serena должна работать с тем же относительным путём')
    check_pins(g,pins)
    clients={k:client(ports[k]) for k in TOOLS}
    for k,tool in TOOLS.items():
        spec=clients[k].connect(tool)
        for m in modules:
            require(set(spec.get('required',[]))<=set(m[k])<=set(spec.get('properties',{})),
                    'Сверьте имена аргументов с tools/list для '+tool)
    rows=[]
    for m in modules:
        path=m['path']
        symbols=names_for(g,path)
        row={'path':path}
        for k,tool in TOOLS.items():
            tokens=set(identifiers(clients[k].call(tool,m[k])))
            row[k]=sorted(s for s in symbols if s.casefold() in tokens)
        rows.append(row)
    check_pins(g,pins)
    save(g.root,capture,dict(schema=1,kind='bsl',pins=pins,modules=rows))
    return dict(capture=capture,modules=len(rows),tools=list(TOOLS.values()))


def bsl_report(g,args):
    data=load(g.root,args['query'],'bsl')
    pins=data.get('pins')
    check_pins(g,pins)
    modules=data.get('modules')
    require(isinstance(modules,list) and len(modules)==len(pins),'Неполная сверка модулей')
    seen=set()
    rows=[]
    for m in modules:
        require(isinstance(m,dict) and set(m)=={'path','atlas','serena'} and isinstance(m['path'],str)
                and m['path'] in pins and m['path'] not in seen,'Неверная запись модуля')
        path=m['path']
        seen.add(path)
        names=names_for(g,path)
        for source in TOOLS:
            require(isinstance(m[source],list) and all(isinstance(s,str) and IDENT.fullmatch(s) for s in m[source]),
                    'Нужны списки имён BSL')
        a,s=(set(x.casefold() for x in m[source]) for source in TOOLS)
        both=sorted(k for k in names if k.casefold() in a & s)
        rows.append(dict(path=path,local=len(names),both=both,
                         atlas_only=sorted(k for k in names if k.casefold() in a-s),
                         serena_only=sorted(k for k in names if k.casefold() in s-a),
                         neither=sorted(k for k in names if k.casefold() not in a|s),
                         outside_index=sorted((a|s)-{n.casefold() for n in names})[:20]))
    return json.dumps(dict(modules=len(rows),evidence='identifier_mentions_only',remote_version_verified=False,
                           report=rows[:args.get('limit',20)]),ensure_ascii=False,indent=2)
