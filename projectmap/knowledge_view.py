"""Compact entity lists for the local HTML and the Markdown atlas."""
from collections import defaultdict
from .knowledge import summary
from .knowledge_tools import adjacency, card

def index(graph):
    data=graph.get('knowledge',{})
    nodes={n['id']:n for n in graph.get('nodes',[])}
    out,inc=adjacency(graph)
    result=[]
    for annotation in graph.get("row_annotations",[]):
        bound=annotation["status"]=="bound"
        paths=annotation["anchor"]["paths"]
        item=dict(kind="annotation",title=annotation["text"],key=annotation["id"],
            path=paths[0] if bound and paths else None,state=annotation["status"],
            links=["prior identity: "+annotation["section"]+":"+annotation["key"],
                   "reason: "+annotation["reason"],"source paths: "+", ".join(paths)])
        proof=annotation.get('scope_source_proof')
        if proof:
            item.update(source=proof['source'],line=proof['line'])
            item['links'].extend(['source SHA256: '+proof['source_sha256'],
                                  'active declaration: '+proof['declaration']])
        result.append(item)
    grouped=defaultdict(list)
    for e in data.get('links',[]):
        grouped[e['from']].append(e['relation']+' → '+e['to'])
        grouped[e['to']].append(e['relation']+' ← '+e['from'])
    for item in data.get('concepts',[]):
        result.append(dict(kind='concept',title=item['title'],key=item['id'],path=item['file'],
                           source=item['source'],line=item['line'],state=item['binding'],
                           tags=item['tags'],auto=item['auto'],links=grouped[item['id']]))
    for note in data.get('notes',[]):
        result.append(dict(kind=note['type'],title=note['title'],source=note['source'],line=note['line'],
                           guards=note.get('guards',[])))
    for item in data.get('inventory',[]):
        result.append(dict(kind='inventory',title=item['title'],key=item['path'],state=item['status'],
                           optional=item['optional'],source=item['source'],line=item['line']))
    for part in graph.get('architecture',{}).get('groups',[]):
        signals=part['signals']
        tags=[part['reason'],'Файлов '+str(part['files']),*part['roles']]
        for key,label in (('route','Маршрутов'),('table','Таблиц'),('ui','Элементов интерфейса'),('tests','Файлов тестов')):
            if signals.get(key):tags.append(label+' '+str(signals[key]))
        notes=[' · '.join(tags)]
        if part['inferred']:notes.append('Граница выведена автоматически. Сверьте с исходниками.')
        if part['evidence']=='path_only':notes.append('Основание ограничено структурой каталогов.')
        if part['uses']:notes.append('Использует '+', '.join(part['uses']))
        if part['used_by']:notes.append('Используется в '+', '.join(part['used_by']))
        if part['test_files']:notes.append('Связи с тестовыми файлами — '+str(part['test_files'])+'. Запуск не подтверждён.')
        entries=part['entry_files']
        result.append(dict(kind='subsystem',title=part['group'],path=entries[0],links=notes,
             relations=[dict(label=p,rel='source_file',path=p) for p in entries[1:]]+
                       [dict(label=p,rel='test_file',path=p) for p in part['related_tests']]))
    for mode in graph.get('behavior',{}).get('entry_modes',[]):
        result.append(dict(kind='entry',title=mode['command'],source=mode['path'],line=mode['line'],
                           state='default' if mode['default'] else 'unverified'))
    from .processes import lines as process_lines
    for n in nodes.values():
        if n['kind'] not in ('ui','table','route'):continue
        row=card(nodes,out,inc,n['id'],24)
        rels=[dict(label=e['label'],path=e['path'],rel=e['relation'],how=e['how'])
              for e in row['relations'] if e['relation']!='declares']
        from .behavior import describe
        result.append(dict(process=process_lines(graph.get('processes',{}).get('by_route',{}).get(n['id'])),behavior=describe(n),failures=n.get('contract',{}).get('failures',[]),kind=n['kind'],title=n['label'],path=n.get('path'),line=n.get('line'),
                           handler=n.get('handler'),guards=[n['guards']] if n.get('guards') else [],
                           columns=', '.join(c['name'] for c in n.get('column_details',[])) or n.get('columns'),ambiguous=row['ambiguous_test_sites'],
                           truncated=row['truncated'],relations=rels))
    return dict(items=result,summary=summary(data) if data else {})


def md(value):
    import html
    return html.escape(str(value)).replace('|','&#124;').replace(chr(96),'&#96;').replace('\n',' ')


def sections(graph):
    model=index(graph)
    lines=['','## Документы и зависимости','',
           'Связи получены при разборе кода и документов. Выполнение проверок не подтверждено.','']
    for src in model['summary'].get('sources',[]):
        lines.append('- '+md(src['role'])+' · '+md(src['path']))
    for kind,name in [('subsystem','Подсистемы и основания'),('entry','Запуск по исходникам'),('route','Маршруты и права'),('table','Таблицы'),('ui','Элементы интерфейса'),
                      ('concept','Понятия из манифеста'),('invariant','Инварианты из документов'),
                      ('decision','Решения из документов'),('annotation','Сохранённые описания и нерешённые привязки'),('inventory','Состав стенда')]:
        rows=[n for n in model['items'] if n['kind']==kind]
        if not rows:continue
        lines+=['','### '+name,'','| Объект | Источник | Связи и признаки |','|---|---|---|']
        for n in rows:
            ref=str(n.get('source') or n.get('path') or '')+'#L'+str(n.get('line') or 1)
            info=[n.get('behavior'),n.get('handler'),n.get('columns'),n.get('state'),*(n.get('guards') or []),*(n.get('links') or [])]
            for step in n.get('process',[]):
                info.append(step['label']+(' '+step['path']+'#L'+str(step['line']) if step.get('path') else ''))
            if n.get('auto'):info.append('автоматическая запись')
            if n.get('optional'):info.append('необязательно')
            if n.get('ambiguous'):info.append('неоднозначных обращений '+str(n['ambiguous']))
            info.extend(e['rel']+' '+e['label']+(' ?' if e.get('how') in ('unique','url_only') else '') for e in n.get('relations',[]))
            if n.get('truncated'):info.append('часть связей скрыта')
            lines.append('| '+md((n.get('key') or '')+' '+n['title'])+' | '+md(ref)+' | '+md(' · '.join(v for v in info if v))+' |')
    return lines
