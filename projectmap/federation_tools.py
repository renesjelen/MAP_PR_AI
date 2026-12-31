"""MCP front doors for explicitly provisioned repository and port evidence.

An agent cannot supply repository roots or a scope file as a tool argument.
The local operator provisions them in fixed files of the coordinator project.
"""
from pathlib import Path
import json
from .freshness import local
from .federation import Federation
from .port_observations import compare
from . import task_tools

def install(server,root):
    root=root.resolve()
    names={'federation_map','port_compare_observations'}
    server.TOOLS=[t for t in server.TOOLS if t[0] not in names]
    session=None
    def federate(_graph,args):
        nonlocal session
        try:
            manifest=local(root,'.projectmap/federation.json')
            scope=local(root,'.projectmap/federation-scope.json')
            if not manifest.is_file() or not scope.is_file():raise ValueError()
            if session is None:session=Federation(manifest,scope)
            allowed={'operation','receipt'}
            if set(args)-allowed:raise ValueError()
            return json.dumps(session.dispatch(args),ensure_ascii=False)
        except (OSError,ValueError,TypeError,KeyError):
            return json.dumps({'ok':False,'error':'not available'})
    def compare_ports(_graph,args):
        try:
            base=local(root,'.projectmap/port-observations')
            def chosen(key):
                rel=Path(args[key])
                if rel.is_absolute() or rel.drive or '..' in rel.parts or not rel.parts:raise ValueError()
                p=local(base,rel)
                if not p.is_file() or p.stat().st_size>16*1024*1024:raise ValueError()
                return p
            if set(args)!={'plan','left','right'}:raise ValueError()
            return json.dumps(compare(chosen('plan'),chosen('left'),chosen('right')),ensure_ascii=False)
        except (OSError,ValueError,TypeError,KeyError,UnicodeError):
            return json.dumps({'ok':False,'error':'not available'})
    for fn in (federate,compare_ports):fn.independent_read=True
    q={'type':'string','minLength':1}
    server.TOOLS.extend([
        ('federation_map','Статическая карта явно разрешённых репозиториев и текущий контракт. Конфигурация и отзыв доступа принадлежат локальному владельцу.',
         {'operation':{'type':'string','enum':['build','summary','export','read']},'receipt':q}),
        ('port_compare_observations','Сравнение наблюдений по одному входу и закреплённым сборкам. Файлы только из .projectmap/port-observations; не запускает исходники.',
         {'plan':q,'left':q,'right':q})])
    task_tools.REQUIRED.update(federation_map=['operation'],port_compare_observations=['plan','left','right'])
    server.HANDLERS.update(federation_map=federate,port_compare_observations=compare_ports)

