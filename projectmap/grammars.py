"""Грамматики tree-sitter: локальный кэш проекта, какие языки доступны и как докачать недостающие.

Грамматики скачиваются один раз в каталог `.projectmap/grammars` проекта (не в git); после этого разбор работает без интернета.
Python разбирается стандартным `ast` и в грамматике не нуждается. Нет пакета `tree-sitter-language-pack` или грамматики —
язык остаётся на файловом уровне, остальной разбор продолжается.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

CACHE_DIR = Path(".projectmap") / "grammars"
CACHE_ENV = "PROJECTMAP_GRAMMARS"  # общий каталог грамматик для нескольких проектов на одной машине


class GrammarUnavailable(RuntimeError):
    """Нет пакета разбора или грамматики конкретного языка."""


@dataclass
class GrammarStatus:
    ready: set[str] = field(default_factory=set)
    failed: dict[str, str] = field(default_factory=dict)  # язык -> причина


def _pack():
    try:
        import tree_sitter_language_pack as pack
    except ImportError as exc:  # пакет не установлен
        raise GrammarUnavailable("не установлен пакет tree-sitter-language-pack") from exc
    return pack


def configure(root: Path) -> Path:
    """Направить кэш грамматик в каталог проекта (или в каталог из переменной PROJECTMAP_GRAMMARS); возвращает его путь."""
    pack = _pack()
    cache = Path(os.environ[CACHE_ENV]).resolve() if os.environ.get(CACHE_ENV) else (root / CACHE_DIR).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    pack.configure(pack.PackConfig(cache_dir=str(cache)))
    return cache


def downloaded(root: Path) -> set[str]:
    """Грамматики, уже лежащие в кэше проекта."""
    pack = _pack()
    configure(root)
    return set(pack.downloaded_languages())


def ensure(root: Path, languages: list[str], *, download: bool = True) -> GrammarStatus:
    """Подготовить грамматики: недостающие докачать (если разрешено). Ошибка одной грамматики не мешает остальным."""
    status = GrammarStatus()
    download=download and os.getenv('PROJECTMAP_OFFLINE')!='1'
    pack = _pack()
    configure(root)
    have = set(pack.downloaded_languages())
    status.ready |= {lang for lang in languages if lang in have}
    for lang in [lang for lang in languages if lang not in have]:
        if not download:
            status.failed[lang] = "нет в кэше"
            continue
        try:
            pack.download([lang])
            status.ready.add(lang)
        except Exception as exc:  # noqa: BLE001 - сеть, неизвестный язык, повреждённый кэш
            status.failed[lang] = f"{exc.__class__.__name__}: {str(exc)[:120]}"
    return status


def grammar_names(languages):
    return sorted({'javascript' if lang=='html' else lang for lang in languages if lang and lang not in ('python','bsl','groovy')})


def cache_fingerprints(root, languages):
    """Only local parser binaries, stable names+SHA; no pack configuration or downloads."""
    import hashlib
    names=grammar_names(languages);result={name:[] for name in names}
    if not names:return result
    directory=Path(os.environ.get(CACHE_ENV) or root/CACHE_DIR).resolve()
    if not directory.is_dir():return result
    aliases={'tree_sitter_'+name:name for name in names}
    if 'csharp' in names:aliases['tree_sitter_c_sharp']='csharp'
    for current,dirs,files in os.walk(directory,followlinks=False):
        base=Path(current)
        dirs[:]=[d for d in dirs if not (base/d).is_symlink() and (base/d).resolve()==base/d]
        for name in sorted(files):
            stem=name.split('.',1)[0]
            if stem.startswith('libtree_sitter_'):stem=stem[3:]  # Linux/macOS native names
            language=aliases.get(stem)
            if language is None:continue
            p=base/name
            try:
                if p.is_symlink() or p.resolve()!=p or not p.is_file():continue
                with p.open('rb') as f:
                    h=hashlib.sha256()
                    for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
                result[language].append([name,h.hexdigest()])
            except OSError:
                # Explicit unavailable marker; cannot be mistaken for a good digest.
                result[language].append([name,'unreadable'])
    return {name:sorted(items) for name,items in result.items()}


def parser_for(root: Path, language: str):
    """Разборщик tree-sitter для языка; GrammarUnavailable, если грамматики нет."""
    pack = _pack()
    configure(root)
    if os.getenv('PROJECTMAP_OFFLINE')=='1' and language not in set(pack.downloaded_languages()):
        raise GrammarUnavailable(f'Grammar unavailable offline: {language}; prepare the local grammar cache, then retry update.')
    try:
        return pack.get_parser(language)
    except Exception as exc:  # noqa: BLE001 - parser acquisition or load failure
        raise GrammarUnavailable(f'Grammar unavailable: {language} ({exc.__class__.__name__}); prepare the local grammar cache and retry update.') from exc
