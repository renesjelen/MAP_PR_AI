"""Ядро projectmap не привязано к чужим путям: в его коде нет личных путей и каталогов конкретной машины.

Проверка общности: всё специфичное идёт через адаптеры и конфиг проекта.
"""

from __future__ import annotations

import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "projectmap"

# признаки привязки к конкретной машине или проекту; проверяются без учёта регистра
FORBIDDEN = (r"c:\\users", r"c:/users", r"/home/\w+/", r"project_map\.db")


def test_package_has_python_files():
    assert list(PACKAGE.glob("*.py")), PACKAGE


def test_core_code_mentions_no_specific_project():
    pattern = re.compile("|".join(FORBIDDEN), re.IGNORECASE)
    hits = []
    for path in sorted(PACKAGE.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{path.relative_to(PACKAGE.parent)}:{number}: {line.strip()[:80]}")
    assert not hits, "ядро привязано к проекту:\n" + "\n".join(hits)
