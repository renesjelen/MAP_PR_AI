"""Compare complete sets of recorded observations, never execute a project's code."""
from __future__ import annotations

import json

from .freshness import local, sha
from .release import read_json, require, valid_sha, words


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def fields(case, where):
    require(isinstance(case, dict) and set(case) == {'outcome', 'value', 'state'}, where + ': нужны outcome/value/state')
    require(case['outcome'] in ('return', 'error') and words(case['state']), where + ': неверный результат')


def compare(root, suite, reference, candidate):
    paths = [local(root.resolve(), p) for p in (suite, reference, candidate)]
    require(not paths[1].samefile(paths[2]), 'Дважды указан один и тот же файл наблюдений')
    hashes = [sha(p) for p in paths]
    spec, left, right = (read_json(p) for p in paths)
    require(isinstance(spec, dict) and spec.get('schema') == 1 and words(spec.get('contract')), 'Нужен contract')
    cases = spec.get('cases')
    require(isinstance(cases, dict) and cases, 'Нет обязательных случаев')
    for key, case in cases.items():
        require(words(key) and isinstance(case, dict) and 'input' in case, 'Нет входа ' + key)
        if 'expected' in case:
            fields(case['expected'], key)
    for result in (left, right):
        require(isinstance(result, dict) and result.get('schema') == 1 and result.get('suite_sha256') == hashes[0],
                'Снимок входных данных не совпадает')
        require(words(result.get('implementation')) and valid_sha(result.get('build_sha256')), 'Нет версии или SHA-256 сборки')
        require(isinstance(result.get('results'), dict) and set(result['results']) == set(cases),
                'Набор случаев неполный или содержит лишние случаи')
    require(left['build_sha256'].lower() != right['build_sha256'].lower(), 'Одинаковая заявленная сборка')
    pinned = ['build_path' in obj for obj in (left,right)]
    require(pinned[0] == pinned[1], 'Нужны пути к обеим сборкам или два журнала без путей')
    if all(pinned):
        for result in (left,right):
            require(words(result['build_path']) and sha(local(root.resolve(),result['build_path'])) ==
                    result['build_sha256'].lower(), 'Хеш файла реализации не совпадает')
    errors = []
    for key, case in cases.items():
        a, b = (r['results'][key] for r in (left, right))
        fields(a, key)
        fields(b, key)
        diff = [field for field in sorted(a) if canonical(a[field]) != canonical(b[field])]
        rejected = [role for role, result in (('reference', a), ('candidate', b))
                    if 'expected' in case and canonical(result) != canonical(case['expected'])]
        if diff or rejected:
            errors.append(dict(case=key, different=diff, violates_expected=rejected))
    require(hashes == [sha(p) for p in paths], 'Входные данные изменились во время сравнения')
    return dict(ok=not errors, contract=spec['contract'], cases=len(cases), failures=errors,
                independently_specified=sum('expected' in c for c in cases.values()),
                observations_only=True, builds_verified=all(pinned), input_sha256=hashes)
