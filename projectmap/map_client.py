"""Read one project with the reviewed MAP_PR_AI portable distribution. Python 3.10+."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys

if __package__:
    from .reading import ReadingClient
else:
    from reading import ReadingClient


def source_hint(query, error):
    """Offer syntax only. Never silently open a path or turn an error into a fact."""
    unknown = 'No unique symbol. Try find.'
    missing = f'Уточните {query}: нет в индексе'
    if error not in (missing, 'Ошибка: '+missing):
        if error.startswith(('Уточните ', 'Ошибка: Уточните ')):
            return unknown
        return error
    parts = query.split('.')
    if not (2 <= len(parts) <= 8 and len(query) <= 160 and all(p.isidentifier() for p in parts)):
        return unknown
    return 'Find the import and call line. For Python use --at PATH:LINE with the original call spelling.'


@contextmanager
def connection(tool, project, *, profile=None, history=None):
    """Separate process for every connection. Only use a trusted installation."""
    tool = Path(tool).resolve(strict=True)
    project = Path(project).resolve(strict=True)
    if not project.is_dir() or tool.is_relative_to(project):
        raise ValueError('Keep the tool outside the project')
    cmd = [str(tool/'runtime/python.exe'),'-B','-X','utf8',str(tool/'map.py'),
           'mcp','--lean','--root',str(project)]
    p = subprocess.Popen(cmd, cwd=tool, text=True, encoding='utf8', stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW',0))
    serial = 0
    active = True
    client = None
    def send(name='', **args):
        nonlocal serial
        if not active or p.poll() is not None:
            raise ConnectionError('Closed MCP connection')
        serial += 1
        params = {'_meta':{'io.modelcontextprotocol/protocolVersion':'2026-07-28',
                           'io.modelcontextprotocol/clientCapabilities':{}}}
        if name:
            params.update(name=name, arguments=args)
        message = dict(jsonrpc='2.0', id=serial, method='tools/call' if name else 'tools/list', params=params)
        p.stdin.write(json.dumps(message)+'\n')
        p.stdin.flush()
        line = p.stdout.readline()
        if not line:
            raise ConnectionError('MCP closed without responding')
        obj = json.loads(line)
        if obj.get('id') != serial or obj.get('jsonrpc') != '2.0' or 'result' not in obj:
            raise ConnectionError('Missing or mismatched MCP result')
        result = obj['result']
        if not name:
            return result['tools']
        return result['content'][0]['text'], result['isError']
    try:
        schema = next((t['inputSchema'] for t in send() if t['name']=='get_symbol_source'), {})
        if 'with_revision' not in schema.get('properties', {}):
            raise RuntimeError('MAP_PR_AI 0.18.0 or a compatible server is required')
        client = ReadingClient(send, profile=profile, history=history)
        yield client
    finally:
        active = False
        if client:
            client.reset()
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.terminate()
            p.wait(timeout=5)
        p.stdout.close()


def main():
    parser = argparse.ArgumentParser(description='Read verified lines from a portable MAP_PR_AI index')
    parser.add_argument('--tool', required=True)
    parser.add_argument('--root', required=True)
    parser.add_argument('--profile')
    parser.add_argument('--focus')
    parser.add_argument('--at', help='Python call site, e.g. entry.py:6')
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('query')
    args = parser.parse_args()
    with connection(args.tool, args.root, profile=args.profile) as client:
        item = client.source(args.query,at=args.at,focus=args.focus,offset=args.offset)
        if item.view == 'error':
            print(item.text, file=sys.stderr)
            hint = item.text if args.at else source_hint(args.query,item.text)
            if hint != item.text:
                print(hint, file=sys.stderr)
            return 1
        print(item.text)
        return 0 if item.view == 'source' else 2


if __name__ == '__main__':
    sys.exit(main())
