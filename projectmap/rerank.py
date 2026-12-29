"""Optional second pass. Only the leader may move to the front."""
import math

from projectmap.intent import words


def promote(best, raw, nodes, query, scorer):
    if len(best) != 5 or raw[best[0]] - max(raw[i] for i in best[1:]) >= .02:
        return best
    try:
        values = list(map(float, scorer(query, [words(nodes[i]["label"]) for i in best])))
    except (OSError, ValueError, TypeError, RuntimeError):
        return best
    if len(values) != 5 or not all(map(math.isfinite, values)):
        return best
    first, second = sorted(range(5), key=values.__getitem__, reverse=True)[:2]
    if first == 0 or values[first] - values[second] < 2:
        return best
    return [best[first], *(i for j, i in enumerate(best) if j != first)]
