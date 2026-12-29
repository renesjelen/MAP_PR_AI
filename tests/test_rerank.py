import pytest
import numpy as np
from projectmap.rerank import promote

NODES = [{"label": f"entryPoint{i}"} for i in range(5)]
BEST = np.array([3, 0, 4, 1, 2])
RAW = np.array([.81, .78, .76, .82, .79])


@pytest.mark.parametrize("position", range(5))
def test_preserves_set_and_relative_order(position):
    def score(query, names):
        assert query == "lookup" and len(names) == 5
        return [3 if i == position else 0 for i in range(5)]
    out = list(promote(BEST, RAW, NODES, "lookup", score))
    assert out == [BEST[position]] + [i for i in BEST if i != BEST[position]]


@pytest.mark.parametrize("response", [None, [], [5]*6, [0,1,1,2,3], [0,0,0,0,float("nan")]])
def test_uncertain_or_invalid(response):
    assert promote(BEST, RAW, NODES, "lookup", lambda *_: response) is BEST


def test_skip_and_failure():
    def unavailable(*args):
        raise TimeoutError
    assert promote(BEST, RAW, NODES, "lookup", unavailable) is BEST
    for best, raw in [(BEST[:4], RAW), (BEST, [0,0,0,1,0])]:
        assert promote(best, raw, NODES, "lookup", lambda *_: pytest.fail()) is best
