"""Two complementary views per function, derived solely from source and graph."""
from projectmap.descriptions import complete, generate, inputs, valid
from projectmap.task_tools import digest

CACHE = "perspectives.json"
LIMIT = 150
PROMPT = ("Сформулируй две короткие русские фразы о функции, строго в одной строке "
          "с разделителем |. Слева — действие или видимый результат на языке пользователя "
          "без кода, справа — роль функции в цепочке вызовов, какие данные принимает и что "
          "возвращает или меняет. Если функция служебная, слева опиши практическое назначение. "
          "Только факты из кода, до 16 слов с каждой стороны. Без заголовков и нумерации.")


def entries(g, nodes):
    for key, fingerprint, prompt in inputs(g, nodes):
        yield key, digest(f"{PROMPT}\n{LIMIT}\n{fingerprint}"), prompt


def pair_ok(text):
    if not isinstance(text, str):
        return False
    parts = [s.strip() for s in text.split("|")]
    return len(parts) == 2 and all(valid(s) for s in parts) and parts[0] != parts[1]


def infer(model, prompt):
    if prompt.startswith("Формат ответа"):
        return complete(model, prompt, "Напиши две короткие русские фразы через вертикальную черту. "
                        "Пример формата: Выводит список | Берёт массив и возвращает HTML.", LIMIT)
    return complete(model, prompt, PROMPT, LIMIT)


def build(g, model, paths, **options):
    return generate(g, model, paths, infer=infer, filename=CACHE, entries=entries,
                    **options, validator=pair_ok, retry="Формат ответа в одну строку: действие | роль в коде.")

def fuse(best, indexes, channels):
    """Reward the two strongest reciprocal ranks. Keep the existing top three."""
    import numpy as np
    if len(best) != 5 or len(indexes) <= 5 or len(channels) < 4:
        return best
    scope = np.asarray(indexes, dtype=int)
    support = np.zeros((len(channels), len(channels[0])))
    votes = np.zeros(support.shape[1], dtype=int)
    # Inputs: name, caller context, graph/UI, original summary, optional action and role.
    for j, scores in enumerate(channels):
        view = np.asarray(scores)[scope]
        if not np.isfinite(view).all():
            return best
        order = scope[np.argsort(-view, kind="stable")]
        support[j, order] = 1 / np.arange(1, len(order)+1)
        votes[order[:5]] += 1
    total = np.sort(support, axis=0)[-2:].sum(axis=0)
    candidates = [i for i in scope if i not in best and votes[i] >= 2]
    # Preserve hits in the graph/UI top three, even after earlier promotions.
    slots = [slot for slot in (4, 3) if support[2, best[slot]] < 1/3]
    if not candidates or not slots:
        return best
    new = max(candidates, key=total.__getitem__)
    slot = min(slots, key=lambda k: total[best[k]])
    if total[new] <= total[best[slot]] + .5:
        return best
    result = list(best)
    result[slot] = new
    return result


class PerspectiveSearch:
    """Load current pairs once per snapshot. No generation at search time."""
    def __init__(self, model):
        self.model = model
        self.graph = None
        self.stamp = None

    def apply(self, g, nodes, vectors, query, best, indexes, channels, use_pairs):
        import numpy as np
        import sqlite3
        from projectmap.descriptions import cache_path, fresh
        try:
            if use_pairs:
                stamp = cache_path(g.root, CACHE).stat().st_mtime_ns
                if self.graph is not g.data or self.stamp != stamp:
                    data = fresh(g, nodes, self.model, filename=CACHE, entries=entries, validator=pair_ok)
                    self.pairs = {key: tuple(s.strip() for s in text.split("|")) for key,text in data.items()}
                    self.graph, self.stamp = g.data, stamp
                action, role = zip(*(self.pairs[nodes[i]["id"]] for i in indexes))
                matrix = vectors.vectors([query, *action, *role])
                extra = np.full((2, len(nodes)), -np.inf)
                extra[:, indexes] = (matrix[1:] @ matrix[0]).reshape(2, -1)
                channels = (*channels, *extra)
            return fuse(best, indexes, channels)
        except (OSError, KeyError, ValueError, sqlite3.Error):
            return best
