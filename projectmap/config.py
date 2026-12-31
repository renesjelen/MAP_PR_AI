"""Конфиг проекта для projectmap: где граф, что не считать (осознанные исключения) и цели охвата по пробам.

Файл `.projectmap/config.yaml` в корне проекта:

    title: название проекта в просмотрщике; по умолчанию имя каталога
    ide: шаблон ссылки «открыть в редакторе» в карточке файла, поля {root}, {path}, {line}, например pycharm://open?file={root}/{path}&line={line}
    graph: путь к графу (json), от корня проекта
    ignore: [маски путей, которые карте не нужны: данные, сторонний код, бинарники]
    targets: {проба: минимальная доля охвата, 0..1}
    metrics: {resolution, seeds, hub_min, cochange_min, cochange_max_files, top, misplaced_share, misplaced_min_size}
    groups: {префикс пути: название подсистемы}; при отсутствии правил границы выводятся по коду
    adapters: [fastapi, sqlalchemy, env, docker, markdown, scripts, web]; пусто — все адаптеры, чей стек есть в проекте
    ignore_env: [маски имён переменных окружения, которые образцу не нужны: системные, тестовые, внутренние]; системные (`PATH`, `HOME`…) пропускаются всегда
    map: {files: [файлы карты, которые правят вместе с кодом], code: [маски кода, правка которого требует карты; пусто — любой код], waiver: строка в сообщении коммита «карта не нужна»}
    privacy: {terms_file: файл со словами, которых не должно быть в коммитах (по одному на строку), не хранится в git}

Маски: `*` — любые символы кроме `/`, `**` — любые символы включая `/`, `?` — один символ.
"""

from __future__ import annotations

import re
from functools import lru_cache
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(".projectmap") / "config.yaml"
DEFAULT_GRAPH = Path(".projectmap") / "out" / "graph.json"
SYSTEM_ENV = frozenset({"PATH", "PATHEXT", "HOME", "USER", "USERNAME", "USERPROFILE", "TEMP", "TMP", "TMPDIR", "APPDATA", "LOCALAPPDATA",
                        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "SYSTEMROOT", "WINDIR", "COMPUTERNAME", "HOSTNAME", "SESSIONNAME",
                        "SHELL", "LANG", "LC_ALL", "PWD", "TERM", "CI", "PYTHONPATH", "PYTHONIOENCODING", "PYTEST_CURRENT_TEST", "VIRTUAL_ENV"})


@dataclass
class Config:
    title: str = ""
    knowledge: dict = field(default_factory=dict)
    ide: str = ""
    graph: str = str(DEFAULT_GRAPH).replace("\\", "/")
    ignore: list[str] = field(default_factory=list)
    targets: dict[str, float] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)  # параметры metrics.MetricsOptions
    architecture: dict = field(default_factory=dict)
    groups: dict[str, str] = field(default_factory=dict)  # префикс пути -> подсистема
    adapters: list[str] = field(default_factory=list)  # пусто — автоопределение
    ignore_env: list[str] = field(default_factory=list)  # маски имён переменных окружения вне проверок образца
    map_files: list[str] = field(default_factory=list)  # файлы карты (хук commit-msg требует их в коммите с правкой кода)
    map_code: list[str] = field(default_factory=list)  # маски кода, правка которого требует карты; пусто — любой код из реестра языков
    map_waiver: str = "Карта: не требуется"  # строка сообщения коммита, снимающая требование (после неё — причина)
    privacy_terms: str = ".projectmap/private-terms.txt"  # слова, запрещённые в коммитах

    description_model: str = ""
    description_perspectives: bool = False
    description_neighbors: bool = False
    description_paths: list[str] = field(default_factory=list)

    def is_env_ignored(self, name: str) -> bool:
        """Системные переменные ОС и перечисленные в `ignore_env` в проверках описания окружения не участвуют (без учёта регистра)."""
        upper = name.upper()
        return upper in SYSTEM_ENV or any(glob_to_regex(p.upper()).match(upper) for p in self.ignore_env)

    scope_paths: frozenset[str] | None = None

    def is_ignored(self, rel_path: str) -> bool:
        if self.scope_paths is not None and rel_path not in self.scope_paths:
            return True
        if private(rel_path):
            return True
        return any(glob_to_regex(pattern).match(rel_path) for pattern in self.ignore)


@lru_cache(maxsize=2048)
def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Маска пути -> регулярное выражение. `dir/**` захватывает всё внутри каталога и сам каталог."""
    out = ""
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if ch == "*":
            out += "[^/]*"
        elif ch == "?":
            out += "[^/]"
        else:
            out += re.escape(ch)
        i += 1
    return re.compile(out + r"\Z")


def parse_config(data: dict[str, Any] | None) -> Config:
    data = data or {}
    config = Config()
    options=data.get("knowledge",{})
    if not isinstance(options,dict) or set(options)-{"enabled","manifest","inventory","map","decisions","instructions","atlas","groups"}:
        raise ValueError("Проверьте раздел knowledge")
    if type(options.get("enabled",True)) is not bool or not all(isinstance(v,str) for k,v in options.items() if k!="enabled"):
        raise ValueError("Укажите строковые пути knowledge и логический enabled")
    config.knowledge=options
    arch=data.get("architecture",{})
    if (not isinstance(arch,dict) or set(arch)-{"mode","min_files"} or arch.get("mode","auto") not in ("auto","legacy")
            or type(arch.get("min_files",3)) is not int or not 2<=arch.get("min_files",3)<=10000):
        raise ValueError("architecture требует mode auto или legacy и min_files от 2 до 10000")
    config.architecture=arch
    config.title = str(data.get("title") or "")
    config.ide = str(data.get("ide") or "")
    if data.get("graph"):
        config.graph = str(data["graph"])
    config.ignore = [str(p) for p in data.get("ignore") or []]
    config.targets = {str(k): float(v) for k, v in (data.get("targets") or {}).items()}
    config.metrics = dict(data.get("metrics") or {})
    config.groups = {str(k).rstrip("/"): str(v) for k, v in (data.get("groups") or {}).items()}
    config.ignore_env = [str(p) for p in data.get("ignore_env") or []]
    map_section = data.get("map") or {}
    config.map_files = [str(p) for p in map_section.get("files") or []]
    config.map_code = [str(p) for p in map_section.get("code") or []]
    config.map_waiver = str(map_section.get("waiver") or config.map_waiver)
    config.privacy_terms = str((data.get("privacy") or {}).get("terms_file") or config.privacy_terms)
    adapters = data.get("adapters") or []
    config.adapters = [] if adapters == "auto" else [str(a) for a in adapters]
    descriptions = data.get("descriptions") or {}
    config.description_neighbors = descriptions.get("neighbors") is True
    config.description_perspectives = descriptions.get("perspectives") is True
    config.description_model = str(descriptions.get("model") or "")
    config.description_paths = [str(p) for p in descriptions.get("paths") or []]
    return config


def load_config(root: Path, path: Path | None = None) -> Config:
    """Прочитать конфиг проекта; нет файла — значения по умолчанию."""
    file = path or (root / CONFIG_PATH)
    if not file.is_file():
        return Config()
    return parse_config(yaml.safe_load(file.read_text(encoding="utf-8")))

PUBLIC_CONFIG_ERROR = "Access scope configuration invalid; run local verify for details."
PUBLIC_CONFIG_EXCEPTIONS = (yaml.YAMLError, ValueError, TypeError, KeyError, OSError, AttributeError)


def load_config_public(root: Path) -> Config:
    """Parse scope without exporting untrusted YAML snippets or raw path errors."""
    try:
        canonical=root.resolve()
        file=canonical/CONFIG_PATH
        if file.resolve()!=file:
            raise ValueError(PUBLIC_CONFIG_ERROR)
        return load_config(canonical)
    except PUBLIC_CONFIG_EXCEPTIONS + (RuntimeError,):
        raise ValueError(PUBLIC_CONFIG_ERROR) from None


def public_config_failure(root: Path, exc: Exception) -> Exception:
    # A YAML parser can include source text even if a concurrent editor has
    # already repaired the file. Other scope validation errors are sanitized
    # when the actual current configuration cannot be parsed.
    if isinstance(exc,ValueError) and exc.args==(PUBLIC_CONFIG_ERROR,):
        return exc
    if isinstance(exc,yaml.YAMLError):
        return ValueError(PUBLIC_CONFIG_ERROR)
    if isinstance(exc,PUBLIC_CONFIG_EXCEPTIONS):
        try:
            load_config_public(root)
        except ValueError:
            return ValueError(PUBLIC_CONFIG_ERROR)
    return exc


def private(path):
    parts = path.replace(chr(92), "/").casefold().split("/")
    return (".codex" in parts or "private-sessions" in parts or
            parts[-2:] == [".projectmap","annotation-adoption.json"] or
            parts[-1] in (".env", "private-terms.txt") or
            (parts[-1].startswith(".env.") and parts[-1] != ".env.example") or
            "/.projectmap/observations/" in "/" + "/".join(parts) or
            "/.projectmap/out/" in "/" + "/".join(parts))
