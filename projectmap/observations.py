"""Local evidence. Only named JSON captures, outside the graph and HTML export."""
from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from .freshness import local, sha
from .release import read_json, require

MAX_BYTES=8*1024*1024
MAX_SPANS=10000


def location(root, name):
    require(isinstance(name,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,60}',name)
            and not re.fullmatch(r'(?i)con|prn|aux|nul|com\d|lpt\d',name),
            'Укажите имя записи без пути и расширения')
    return local(root.resolve(),'.projectmap/observations/'+name+'.json')


def load(root,name,kind):
    path=location(root,name)
    require(path.is_file() and path.stat().st_size<=MAX_BYTES,'Нет записи или размер больше 8 МиБ')
    data=read_json(path)
    require(isinstance(data,dict) and type(data.get('schema')) is int and data['schema']==1 and data.get('kind')==kind,
            'Неизвестный формат записи '+kind)
    return data


def save(root,name,data):
    path=location(root,name)
    payload=json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False).encode('utf8')
    require(len(payload)<=MAX_BYTES,'Слишком большой объём наблюдений')
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as f:
        f.write(payload)


def check_pins(g,pins):
    require(isinstance(pins,dict) and 0<len(pins)<=MAX_SPANS,'Нужен непустой набор хешей')
    for path,digest in pins.items():
        node=g.nodes.get('file:'+path)
        require(node and node.get('content_sha256')==digest and sha(local(g.root,path))==digest,
                'Запись не соответствует карте или исходникам выбранной версии: '+path)


def trace_report(g,args):
    data=load(g.root,args['query'],'trace')
    pins=data.get('pins')
    check_pins(g,pins)
    require(data.get('profile')==args.get('profile'),'Укажите тот же профиль, что и при записи')
    spans=data.get('spans')
    require(isinstance(spans,list) and 0<len(spans)<=MAX_SPANS,'Ожидается от 1 до 10000 вызовов')
    seen={}
    used=set()
    counts=Counter()
    times=Counter()
    edges=Counter()
    previous=-1
    for span in spans:
        require(isinstance(span,dict) and set(span)=={'id','symbol','parent','start_ns','end_ns'},'Неверные поля вызова')
        ident,parent,key,start,end=(span[k] for k in ('id','parent','symbol','start_ns','end_ns'))
        require(all(type(v) is int for v in (ident,start,end)),'Нужны целые значения времени и id')
        require(0<=start<=end and start>=previous and ident>0 and ident not in seen,'Повтор id или неверная хронология')
        previous=start
        require(isinstance(key,str) and 'sym:'+key in g.nodes,'Символ вне индекса или профиля')
        path=g.nodes['sym:'+key]['path']
        require(path in pins,'Отсутствует хеш исходника')
        used.add(path)
        if parent is not None:
            require(type(parent) is int and parent in seen and end<=seen[parent]['end_ns'],'Родитель не найден или время вне интервала')
            edges[(seen[parent]['symbol'],key)]+=1
        seen[ident]=span
        counts[key]+=1
        times[key]+=end-start
    require(used==set(pins),'Есть хеши файлов без вызовов')
    links=[]
    for (a,b),n in edges.items():
        matching=[e for e in g.out.get('sym:'+a,[]) if e['rel'] in ('calls','calls_ref','covers') and e['to']=='sym:'+b]
        status='not_in_static_graph'
        if matching:
            status='inferred' if all(e.get('how') in ('url_only','unique') for e in matching) else 'static'
        links.append(dict(source=a,target=b,count=n,status=status))
    links.sort(key=lambda e:(e['status']!='not_in_static_graph',-e['count']))
    limit=args.get('limit',20)
    output=dict(capture=args['query'],profile=args.get('profile'),calls=len(spans),elapsed_ns=max(s['end_ns'] for s in spans)-spans[0]['start_ns'],
                unique_symbols=len(counts),unique_edges=len(links),observed_only=sum(e['status']=='not_in_static_graph' for e in links),
                frequent=[dict(symbol=k,calls=n,inclusive_ns=times[k]) for k,n in counts.most_common(limit)],
                edges=links[:limit],tests_executed=False)
    if args.get('journey'):
        route=getattr(g,'profile_journeys',{}).get(args['journey'])
        require(route,'Укажите профиль с указанным маршрутом')
        steps=route['steps']
        pos=0
        for s in spans:
            if pos<len(steps) and s['symbol']==steps[pos]:
                pos+=1
        output['journey']=dict(id=args['journey'],ordered_subsequence=pos==len(steps),
                                matched_prefix=pos,remaining_in_order=steps[pos:],
                                absent=[s for s in steps if not counts[s]])
    return json.dumps(output,ensure_ascii=False,indent=2)


class Recorder:
    """Opt-in, single-thread synchronous Python capture. No arguments, locals or return values."""
    def __init__(self,root,name,profile=None):
        self.root=Path(root).resolve()
        self.name=name
        self.profile=profile

    def __enter__(self):
        from .config import load_config
        from .release import read_model
        from .context import load_graph
        require(sys.getprofile() is None,'В этом потоке уже есть профилировщик')
        require(not location(self.root,self.name).exists(),'Запись уже существует')
        cfg=load_config(self.root)
        graph=load_graph(local(self.root,cfg.graph))
        subset=None
        if self.profile:
            selected=read_model(self.root,graph,check_disk=True)['profiles'].get(self.profile)
            require(selected,'Неизвестный профиль')
            subset=selected['pins']
        self.symbols={}
        self.files={}
        self.pins={}
        self.frames={}
        self.spans=[]
        self.full=False
        for node in graph['nodes']:
            path=node.get('path')
            if not path or (subset is not None and path not in subset):
                continue
            if node['kind']=='file' and path.endswith('.py'):
                self.files[path]=node['content_sha256']
            if node['kind']=='symbol' and node.get('lang')=='py' and node['sub'] not in ('class','constant'):
                key=(str(self.root/path),node['label'],node['line'])
                self.symbols[key]=(node['id'][4:],path) if key not in self.symbols else None
        for path,digest in self.files.items():
            require(sha(local(self.root,path))==digest,'Обновите индекс перед записью: '+path)
        self.start=time.perf_counter_ns()
        sys.setprofile(self._event)
        return self

    def _event(self,frame,event,arg):
        if event=='return':
            item=self.frames.pop(id(frame),None)
            if item is not None:
                item['end_ns']=time.perf_counter_ns()-self.start
        elif event=='call':
            code=frame.f_code
            entry=self.symbols.get((code.co_filename,code.co_name,code.co_firstlineno))
            if not entry or code.co_flags & (0x20|0x80|0x200):
                return
            if len(self.spans)>=MAX_SPANS:
                self.full=True
                return
            key,path=entry
            self.pins[path]=self.files[path]
            parent=self.frames.get(id(frame.f_back))
            item=dict(id=len(self.spans)+1,symbol=key,parent=parent['id'] if parent else None,
                      start_ns=time.perf_counter_ns()-self.start,end_ns=None)
            self.spans.append(item)
            self.frames[id(frame)]=item

    def __exit__(self,kind,value,tb):
        sys.setprofile(None)
        if kind is not None:
            return False
        require(not self.full and not self.frames and self.spans,'Запись пуста, неполна или превышен лимит вызовов')
        for path,digest in self.pins.items():
            require(sha(local(self.root,path))==digest,'Исходник изменился во время записи: '+path)
        save(self.root,self.name,dict(schema=1,kind='trace',profile=self.profile,pins=self.pins,spans=self.spans))
