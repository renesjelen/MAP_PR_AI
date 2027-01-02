"""Контекст проекта для проб: корень, граф, конфиг, список файлов и разбор графа по файлам.

Список файлов берётся из git (`git ls-files`), а вне git — обходом каталога без служебных папок.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from functools import cached_property
from pathlib import Path
from typing import Any

from projectmap.config import Config, private

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".pytest_cache", "dist", "build"}
FILE_LINK_RELATIONS = {"calls", "calls_ref", "imports", "inherits", "runs", "refers_to"}


def git_inventory_excludes(config,root=None):
    """Prune only literal directories already excluded by map policy.

    Git applies these excludes to untracked files; tracked files are still
    independently filtered by Config.is_ignored. Do not translate wildcard
    rules: Git and MAP_PR_AI glob semantics differ. Bound Windows command size.
    """
    if config is None:return []
    result=[];size=0; directories={}
    def exact_directory(prefix):
        if root is None:return True
        parent=root.resolve()
        for part in prefix.split('/'):
            if parent not in directories:
                try:directories[parent]=os.listdir(parent)
                except OSError:return False
            # Git can apply case-insensitive ignore matching. Only prune an
            # existing uniquely exact directory, not differently cased files.
            if [x for x in directories[parent] if x.casefold()==part.casefold()]!=[part]:return False
            child=parent/part
            if not child.is_dir() or child.resolve().as_posix()!=child.as_posix():return False
            parent=child
        return True
    for pattern in sorted(set(config.ignore),key=lambda p:(len(p),p)):
        if not pattern.endswith('/**'):continue
        prefix=pattern[:-3]
        if not re.fullmatch(r'[A-Za-z0-9._/-]+',prefix) or prefix.startswith('/') or '..' in prefix.split('/') or '.' in prefix.split('/'):continue
        if not exact_directory(prefix):continue
        arg='--exclude=/'+prefix+'/'
        if size+len(arg)+1>16000:break
        result.append(arg);size+=len(arg)+1
    return result


def tracked_files(root: Path, *, config=None) -> list[str]:
    """Include new Git files. Apply exclusions before filesystem probes when indexing."""
    from .scope import authority
    scope = authority(root, config)
    if scope is not None:
        # Do not enumerate, resolve, stat or read inactive files. Exact allowed
        # pins are the bounded source inventory; canonical config still applies.
        base = root.resolve()
        return sorted(p for p in scope.pins if (config is None or not config.is_ignored(p))
                      and (base/p).resolve() == base/p and (base/p).is_file())
    try:
        out = subprocess.run(["git", "-C", str(root), "--no-optional-locks", "-c", "core.fsmonitor=false", "ls-files", "-z", "--cached", "--others", "--exclude-standard", *git_inventory_excludes(config,root)], stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=12).stdout
        names = [p for p in out.decode("utf-8").split("\0") if p]
        return sorted({p for p in names if not private(p) and (config is None or not config.is_ignored(p)) and (root/p).is_file() and (root/p).resolve() == root.resolve()/p})
    except subprocess.TimeoutExpired as exc:
        raise ValueError('Git inventory timed out; retry after verifying local Git access.') from exc
    except (OSError, subprocess.CalledProcessError):
        pass
    found: list[str] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not private(Path(current,d,"_").relative_to(root).as_posix()) and Path(current,d).resolve()==Path(current).resolve()/d]
        for name in files:
            found.append(Path(current, name).relative_to(root).as_posix())
    return sorted(p for p in found if not private(p) and (config is None or not config.is_ignored(p)) and not (root/p).is_symlink())


def load_graph(path: Path) -> dict[str, Any]:
    from .schema import require_graph_version
    graph = json.loads(path.read_text(encoding="utf-8"))
    require_graph_version(graph)
    return graph


class ProjectContext:
    def __init__(self, root: Path, graph: dict[str, Any], config: Config) -> None:
        self.root = root
        self.graph = graph
        self.config = config

    @cached_property
    def tracked(self) -> list[str]:
        return tracked_files(self.root)

    @cached_property
    def considered(self) -> list[str]:
        """Файлы, которые карта должна знать: всё отслеживаемое, кроме осознанных исключений конфига."""
        return [p for p in self.tracked if not self.config.is_ignored(p)]

    @property
    def ignored_count(self) -> int:
        return len(self.tracked) - len(self.considered)

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8-sig", errors="replace")

    @cached_property
    def nodes(self) -> list[dict[str, Any]]:
        return self.graph.get("nodes", [])

    @cached_property
    def edges(self) -> list[dict[str, Any]]:
        return self.graph.get("edges", [])

    def nodes_of(self, kind: str) -> list[dict[str, Any]]:
        return [n for n in self.nodes if n.get("kind") == kind]

    @cached_property
    def file_node_ids(self) -> dict[str, str]:
        """Путь файла -> id узла."""
        return {n["path"]: n["id"] for n in self.nodes_of("file") if n.get("path")}

    @cached_property
    def file_ids(self) -> set[str]:
        return set(self.file_node_ids.values())

    @cached_property
    def file_of_symbol(self) -> dict[str, str]:
        """id символа -> id файла, где он определён (по связям `defines`)."""
        return {e["to"]: e["from"] for e in self.edges if e.get("rel") == "defines" and e.get("from") in self.file_ids}

    def file_of(self, node_id: str) -> str | None:
        if node_id in self.file_of_symbol:
            return self.file_of_symbol[node_id]
        return node_id if node_id in self.file_ids else None

    @cached_property
    def file_links(self) -> set[tuple[str, str]]:
        """Направленные связи между файлами (id файлов): вызовы, импорты, запуски, ссылки; связи символов сводятся к файлам."""
        links: set[tuple[str, str]] = set()
        for e in self.edges:
            if e.get("rel") in FILE_LINK_RELATIONS or str(e.get("rel", "")).startswith("m:"):
                a, b = self.file_of(e["from"]), self.file_of(e["to"])
                if a and b and a != b:
                    links.add((a, b))
        return links

    @cached_property
    def touched_by(self) -> dict[str, set[str]]:
        """Узел -> виды связей, в которых он участвует (любым концом)."""
        touched: dict[str, set[str]] = {}
        for e in self.edges:
            touched.setdefault(e["from"], set()).add(e["rel"])
            touched.setdefault(e["to"], set()).add(e["rel"])
        return touched
