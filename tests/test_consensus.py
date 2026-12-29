import numpy as np
import pytest
from projectmap.consensus import promote

BEST = [4,2,5,0,1]
NODES = [dict(id=i, label="entryPoint") for i in range(6)]
TEXT = {i:str(i) for i in range(6)}
PAIRS = {i:("action","role") for i in range(6)}


def run(position, scorer, pairs=PAIRS):
    v = np.zeros((2,6))
    v[:,BEST[position]] = 1
    v[:,3] = 2  # Highest external match must never enter the five.
    return promote(BEST,v,v,"lookup",NODES,TEXT,TEXT,pairs,scorer)


@pytest.mark.parametrize("position",range(1,5))
def test_preserves_other_hits(position):
    def score(query, texts):
        assert len(texts)==15 and query=="lookup" and texts[-1].endswith("action role")
        values = np.zeros((3,5))
        values[:2,position] = 3
        return values.flatten()
    result = run(position,score)
    assert result == [BEST[position]]+[i for j,i in enumerate(BEST) if j!=position]


@pytest.mark.parametrize("values",[[],None,[0]*15,[float("nan")]*15,
                                   [0,0.5,0,0,0]*3,[0,0,3,0,0]*3,[0,9,0,0,0]+[0]*10])
def test_fallback(values):
    assert run(1,lambda *_:values) is BEST


def test_skip_and_timeout():
    def unavailable(*args):
        raise TimeoutError
    assert run(0,lambda *_:pytest.fail()) is BEST
    assert run(2,lambda *_:pytest.fail(),{}) is BEST
    assert run(3,unavailable) is BEST
