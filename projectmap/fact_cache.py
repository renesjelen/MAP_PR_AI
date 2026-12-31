"""Disposable, versioned JSON cache of extraction results for the working graph."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from contextvars import ContextVar
from pathlib import Path
from . import __version__
from .freshness import local
from .model import FileFacts, Symbol, Call, Import, Element
from .python_calls import Link, BranchImport, Bindings

STORE = '.projectmap/private-sessions/facts/'
PRIMARY_STORE = '.projectmap/private-sessions/primary-facts/'
LIMIT = 64 * 1024 * 1024
FAIL = (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError, OSError)


# Bound the UTF-8 conversion and write buffer. The stdlib encoder can still
# emit a whole escaped scalar as one fragment; no complete aggregate string is built.
_SLICE = 16 * 1024
_BUFFER = 64 * 1024
CACHE_TEMP_PREFIX = 'tmp-mapcache-'
# Keep the four-argument private streaming helper compatible with the exact B
# failure hooks. Only FactCache.save binds a guard; direct serializer tests do not.
_CACHE_AUTHORITY = ContextVar('projectmap_cache_authority', default=None)


def _authority_changed(root):
    bound = _CACHE_AUTHORITY.get()
    if bound is None:
        return False
    expected_root, expected = bound
    if root != expected_root:
        return True
    from .scope import authority, stamp, MODEL
    from .config import load_config_public
    if expected is None and not (root/MODEL).exists():
        return False
    try:
        return stamp(authority(root, load_config_public(root))) != expected
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        return True


def _stream_cache(root, rel, value, limit):
    """Return (digest or None, over-limit). Publish only a complete valid cache.

    Keep validating/encoding the tail after exceeding the byte cap: a malformed
    value must fail before KEY fallback, just as the old complete serialization did.
    A graceful write failure never replaces the previous slot.
    """
    out = None
    temporary = None
    failed = False
    over = False
    total = 0
    digest = hashlib.sha256()
    buffer = bytearray()

    def flush_buffer():
        if buffer:
            if out.write(buffer) != len(buffer):
                raise OSError('Incomplete cache write')
            digest.update(buffer)
            buffer.clear()

    try:
        try:
            path = local(root, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            out = tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, prefix=CACHE_TEMP_PREFIX, delete=False)
            temporary = Path(out.name)
        except (OSError, ValueError):
            # Still measure/validate the stream for the same overflow fallback.
            failed = True
        encoder = json.JSONEncoder(ensure_ascii=False, separators=(',', ':'))
        for fragment in encoder.iterencode(value):
            for offset in range(0, len(fragment), _SLICE):
                data = fragment[offset:offset+_SLICE].encode('utf8')
                total += len(data)
                if total > limit:
                    over = True
                    buffer.clear()
                if not over and not failed:
                    buffer.extend(data)
                    if len(buffer) >= _BUFFER:
                        try:
                            flush_buffer()
                        except OSError:
                            failed = True
                            buffer.clear()
        if over or failed:
            return None, over
        flush_buffer()
        out.flush()
        os.fsync(out.fileno())
        out.close()
        if _authority_changed(root):
            return None, False
        os.replace(temporary, path)
        return digest.hexdigest(), False
    finally:
        try:
            if out is not None and not out.closed:
                out.close()
        finally:
            if temporary is not None:
                if temporary.is_file() and _authority_changed(root):
                    # Scope-changed partial or complete generated data is owner
                    # history, never an active cache slot. Recovery retries any
                    # failed quarantine under its publication lock.
                    from .primary_update import quarantine_file
                    quarantine_file(root, temporary)
                else:
                    temporary.unlink(missing_ok=True)


def git_paths(root):
    """Prioritize Git changes. Only the complete content snapshot decides reuse."""
    if not (root/'.git').exists():
        return set()
    try:
        paths = set()
        for args in (['diff','--no-ext-diff','--no-textconv','--name-only','-z','HEAD','--','.'],
                     ['ls-files','--others','--exclude-standard','-z','--','.']):
            out = subprocess.run(['git','-C',str(root),*args],capture_output=True,check=True,timeout=10)
            paths.update(os.fsdecode(p) for p in out.stdout.split(b'\0') if p)
        return paths
    except (OSError, subprocess.SubprocessError):
        return set()


def _binding(x):
    if isinstance(x, Link):
        return ['link', x.module, x.member, x.line, x.prefix]
    if isinstance(x, BranchImport):
        return ['branch', _binding(x.link), x.end]
    if isinstance(x, tuple):
        return ['many', *map(_binding, x)]
    return x


def _restore(x):
    if x is None or isinstance(x, str):
        return x
    if x[0] == 'link':
        return Link(*x[1:])
    if x[0] == 'branch':
        return BranchImport(_restore(x[1]), x[2])
    if x[0] == 'many':
        return tuple(map(_restore, x[1:]))
    raise ValueError('bad binding')


def _names(names, fn):
    return {k:fn(v) for k,v in names.items()}


def _encode(f):
    b = f.bindings
    scopes = None if b is None else [
        _names(b.exports, _binding),
        [[line, name, _binding(value)] for (line,name),value in b.sites.items()],
        {k:_names(v,_binding) for k,v in b.classes.items()}]
    return json.dumps(dict(vars(f),bindings=scopes),default=vars,ensure_ascii=False,separators=(',',':'))


def _decode(raw):
    obj = json.loads(raw)
    for k, cls in [('symbols',Symbol),('calls',Call),('imports',Import),('elements',Element)]:
        obj[k] = [cls(**row) for row in obj[k]]
    for s in obj['symbols']:
        if s.span is not None:
            s.span = tuple(s.span)
    for k in ('registrations','modules'):
        obj[k] = list(map(tuple,obj[k]))
    b = obj['bindings']
    if b is not None:
        obj['bindings'] = Bindings(_names(b[0],_restore),
            {(n,q):_restore(v) for n,q,v in b[1]},
            {k:_names(v,_restore) for k,v in b[2].items()})
    return FileFacts(**obj)


class FactCache:
    def __init__(self,root,inputs,previous,*,store=STORE):
        if store not in (STORE,PRIMARY_STORE):raise ValueError('Invalid cache store')
        self.store=store
        self.root = root
        self.inputs = inputs
        self.key = [2,__version__,sys.implementation.cache_tag,inputs['metadata'],
                    os.environ.get('PROJECTMAP_GRAMMARS')]
        self.grammars = {}
        self.old = {}
        self.observations = {}
        self.pending = {}
        self.texts = {}
        self.new = {}
        self.parsed = 0
        self.reused = 0
        self.size = 0
        from .scope import authority, stamp
        scope=authority(root)
        self.authority_stamp=stamp(scope)
        if not previous.get('facts') or (scope is not None and previous.get('scope_digest')!=scope.digest):
            return
        try:
            path = local(root,self.store+previous['slot']+'.json')
            if path.stat().st_size > LIMIT:
                return
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != previous['facts']:
                return
            key, entries, observations = json.loads(raw)
            if key == self.key and isinstance(entries,dict):
                self.old = entries
                if isinstance(observations,dict):
                    self.observations = observations
        except FAIL:
            pass

    def read(self, path):
        from .graphbuf import MAX_FILE_BYTES
        file = local(self.root,path)
        with file.open('rb') as stream:
            raw = stream.read(MAX_FILE_BYTES+1)
        if len(raw) > MAX_FILE_BYTES:
            return None
        if hashlib.sha256(raw).hexdigest() != self.inputs['files'][path]:
            raise ValueError('Файл изменился во время чтения')
        try:
            return raw.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
        except UnicodeDecodeError:
            return None

    def extract(self,parse,path,lang,text,sha,text_sha):
        grammar = 'javascript' if lang == 'html' else lang
        if grammar not in self.grammars:
            stamp = None
            if grammar not in ('python', 'bsl', 'groovy'):
                directory = Path(os.environ.get('PROJECTMAP_GRAMMARS') or self.root/'.projectmap/grammars')
                try:
                    from .freshness import sha as file_hash
                    stamp = sorted((p.name,file_hash(p)) for p in directory.rglob('tree_sitter_'+grammar+'.*')
                                   if p.is_file() and not p.is_symlink())
                except OSError:
                    stamp = []
                if not stamp:
                    self.parsed += 1
                    return parse(self.root,path,text)
                stamp = [list(pair) for pair in stamp]
            self.grammars[grammar] = stamp
        key = [lang,sha,text_sha,self.grammars[grammar]]
        try:
            saved, raw = self.old[path]
            if key == saved:
                facts = _decode(raw)
                if facts.path == path and not facts.error:
                    self.reused += 1
                    self._keep(path,key,raw)
                    return facts
        except FAIL:
            pass
        self.parsed += 1
        facts = parse(self.root,path,text)
        if not facts.error:
            try:
                self._keep(path,key,_encode(facts))
            except FAIL:
                pass
        return facts

    def _keep(self,path,key,raw):
        if self.size + len(raw) <= LIMIT:
            self.new[path] = [key,raw]
            self.size += len(raw)

    def scan(self, adapter, path, schema, collect):
        # Reuse only raw observations for successfully decoded files.
        # Handlers, owners and edges depend on the current graph.
        if path not in self.new:
            return collect()
        key = adapter + ':' + path
        stamp = self.new[path][0]
        try:
            old_stamp, rows = self.observations[key]
            if (stamp == old_stamp and isinstance(rows,list)
                    and all(isinstance(row,list) and len(row)==len(schema)
                            and all(type(v) is t for v,t in zip(row,schema))
                            and row[-1] > 0 for row in rows)):
                self.pending[key] = [stamp,rows]
                return rows
        except FAIL:
            pass
        rows = list(collect())
        self.pending[key] = [stamp,rows]
        return rows

    def release_build_inputs(self):
        """After the builder and adapters return, detach build-only inputs.

        Cached raw strings and observation rows can be shared with new/pending.
        Drop references, never mutate shared collections or serialization state.
        A new build requires a new FactCache instance.
        """
        self.old = {}
        self.observations = {}
        self.texts = {}

    def save(self,slot):
        token=_CACHE_AUTHORITY.set((self.root,self.authority_stamp))
        try:
            rel = self.store+slot+'.json'
            digest, over = _stream_cache(self.root,rel,[self.key,self.new,self.pending],LIMIT)
            if over:
                from .dependencies import KEY
                if self.pending.pop(KEY, None) is not None:
                    self.dependencies['reason'] = 'cache_limit'
                    digest, over = _stream_cache(self.root,rel,[self.key,self.new,self.pending],LIMIT)
            if not over:
                return digest
        except FAIL:
            pass
        finally:
            _CACHE_AUTHORITY.reset(token)
        return None
