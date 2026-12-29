from legacy import total as original
from current import total as candidate

def test_totals():
    for prices in ([], [10], [19, 30], [0, 0, 240]):
        assert original(prices) == candidate(prices)

if __name__ == '__main__':
    test_totals()
    print('PASS: 4 paired cases, revision demo-v1')
