"""Conservative bilingual BSL extractor. Never evaluate module code or query strings."""
from __future__ import annotations

import re
from .model import Symbol, Call, FileFacts

IDENT = r'[^\W\d]\w*'
HEADER = re.compile(r'^\s*(?:(?:Асинх|Async)\s+)?(Процедура|Функция|Procedure|Function)\s+('+IDENT+r')\s*\(', re.I)
END = re.compile(r'^\s*(КонецПроцедуры|КонецФункции|EndProcedure|EndFunction)\b',re.I)
CALL = re.compile(r'(?<![\w.])('+IDENT+r'(?:\s*\.\s*'+IDENT+r')*)\s*\(')
SKIP = {'if','если','пока','while','для','for','иначеесли','elsif','not','не','and','и','или','or','return','возврат'}
PROC = {'процедура','procedure','конецпроцедуры','endprocedure'}


def mask(lines):
    quoted = False
    for line in lines:
        out = list(line)
        i = 0
        while i < len(line):
            if not quoted and line.startswith('//', i):
                out[i:] = ' ' * (len(line)-i)
                break
            if line[i]=='"':
                out[i]=' '
                if quoted and line.startswith('""',i):
                    out[i+1]=' '
                    i+=2
                    continue
                quoted=not quoted
            elif quoted:
                out[i]=' '
            i+=1
        yield ''.join(out)


def module_name(path):
    parts=path.replace('\\','/').split('/')
    for i, folder in enumerate(parts[:-1]):
        if folder.casefold() in ('commonmodules','общиемодули') and i+1 < len(parts)-1:
            return parts[i+1]
    return parts[-1].rsplit('.',1)[0]


def extract_bsl(path,text):
    lines=text.splitlines(keepends=True)
    facts=FileFacts(path,'bsl','structural',lines=len(lines))
    seen=set()
    active=None
    offset=0
    for num,(raw,line) in enumerate(zip(lines,mask(lines)),1):
        next_byte=offset+len(raw.encode('utf8'))
        start=HEADER.match(line)
        if start:
            if active:
                facts.error='Незакрытая процедура или функция BSL'
            active=(start[2],start[1].casefold() in PROC,num,offset)
            header=True
        elif active:
            name,procedure,first,begin=active
            end=END.match(line)
            if end:
                if procedure!=(end[1].casefold() in PROC) or header or name.casefold() in seen:
                    facts.error='Повторная или неполная декларация BSL'
                else:
                    seen.add(name.casefold())
                    signature=' '.join(s.strip() for s in lines[first-1:header_end])
                    facts.symbols.append(Symbol(name,name,'procedure' if procedure else 'function',path,first,num,
                                                signature=signature,lang='bsl',span=(begin,next_byte)))
                active=None
            elif not header and not line.lstrip().startswith(('#','&')):
                for m in CALL.finditer(line):
                    parts=re.split(r'\s*\.\s*',m[1])
                    if parts[-1].casefold() not in SKIP:
                        facts.calls.append(Call(path,name,parts[-1],'.'.join(parts[:-1]),num))
        if active and header and ')' in line:
            header=False
            header_end=num
        offset=next_byte
    if active:
        facts.error='Нет закрывающей строки BSL'
    return facts
