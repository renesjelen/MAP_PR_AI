"""Local handoff, isolated from the public map. Read Codex only on opt-in."""
import json
import os
import re
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from uuid import UUID

def records(stream):
    for line in stream:
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                yield row
        except (ValueError, UnicodeError):
            continue

def clean(text):
    text = re.sub(r'(?i)\b(password|secret|token|api[_-]?key|authorization)\s*[:=]\s*(?:bearer\s+)?\S+',r'\1=[hidden]',text)
    return re.sub(r'\b(?:sk-|ghp_|github_pat_)[\w-]{12,}', '[hidden]', text)

def message(event):
    p = event.get('payload')
    if event.get('type') != 'response_item' or not isinstance(p,dict) or p.get('type') != 'message':
        return
    role = p.get('role')
    if role != 'user' and not (role == 'assistant' and p.get('phase') == 'final_answer'):
        return
    kind = 'input_text' if role == 'user' else 'output_text'
    text = '\n'.join(c['text'] for c in p.get('content') or [] if isinstance(c,dict)
                     and c.get('type') == kind and isinstance(c.get('text'),str)).strip()
    if not text or text.startswith(('<environment_context>', '<permissions instructions>', '# AGENTS.md instructions', '<turn_aborted>', '<subagent_notification')):
        return
    if text.startswith('# Files mentioned') and '## My request:' in text:
        text = text.split('## My request:',1)[1].strip()
    return dict(ts=str(event.get('timestamp','')),role=role,text=clean(text))

class Journal:
    def __init__(self,root,codex=False):
        self.root = root.resolve()
        self.folder = self.root/'.projectmap/private-sessions'
        self.codex = codex
        self.seen = {}

    def check(self,path):
        if path.resolve() != path or path.is_symlink():
            raise ValueError('Ссылка в пути журнала')
        return path

    def path(self,key):
        if key != 'notes':
            key = str(UUID(key))
        return self.check(self.folder/(key+'.jsonl'))

    def load(self,key):
        path = self.path(key)
        if not path.exists():
            return []
        with path.open('rb') as f:
            return list(records(f))

    def save(self,key,items):
        path = self.path(key)
        self.folder.mkdir(parents=True,exist_ok=True)
        from .init import ensure_gitignore
        ensure_gitignore(self.check(self.root/'.gitignore').parent)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=self.folder,delete=False) as f:
            for row in items:
                f.write(json.dumps(row,ensure_ascii=False)+'\n')
        os.replace(f.name,path)

    def note(self,text):
        self.save('notes',self.load('notes')+[dict(ts=datetime.now(timezone.utc).isoformat(),role='note',text=clean(text))])

    def sync(self):
        if not self.codex:
            return 0
        home = Path(os.getenv('CODEX_HOME') or Path.home()/'.codex')/'sessions'
        added = 0
        for path in home.rglob('*.jsonl'):
            try:
                if path.resolve()!=path:
                    continue
                stat = path.stat()
                stamp = (stat.st_mtime_ns,stat.st_size)
                if self.seen.get(path)==stamp:
                    continue
                with path.open('rb') as f:
                    events = records(f)
                    head = next(events,{})
                    if head.get('type')!='session_meta':
                        continue
                    meta = head['payload']
                    if not Path(meta['cwd']).is_absolute() or Path(meta['cwd']).resolve()!=self.root:
                        self.seen[path]=stamp
                        continue
                    key = str(UUID(meta['id']))
                    rows = []
                    for event in events:
                        if event.get('type') in ('session_meta','turn_context'):
                            cwd = (event.get('payload') or {}).get('cwd')
                            if cwd and Path(cwd).resolve()!=self.root:
                                break
                        row = message(event)
                        if row:
                            rows.append(row)
            except (OSError,ValueError,KeyError,TypeError):
                continue
            existing = self.load(key)
            unique = {(r['ts'],r['role'],r['text']):r for r in existing+rows}
            if len(unique)>len(existing):
                self.save(key,sorted(unique.values(),key=lambda r:r['ts']))
                added += len(unique)-len(existing)
            self.seen[path]=stamp
        return added

    def sessions(self,g,args):
        self.sync()
        data = []
        for path in self.check(self.folder).glob('*.jsonl'):
            if path.stem!='notes' and not re.fullmatch('[a-f0-9-]{36}',path.stem):
                continue
            rows = self.load(path.stem)
            if rows:
                data.append(dict(id=path.stem,count=len(rows),first=rows[0]['ts'],last=rows[-1]['ts']))
        return json.dumps(sorted(data,key=lambda d:d['last'],reverse=True)[:args.get('limit',20)],ensure_ascii=False)

    def read(self,g,args):
        self.sync()
        rows = self.load(args['query'])
        limit = args.get('limit',6)
        start = args.get('offset',max(0,len(rows)-limit))
        return json.dumps(dict(total=len(rows),offset=start,messages=rows[start:start+limit]),ensure_ascii=False)
