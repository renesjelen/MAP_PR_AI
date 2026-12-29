from src.cart import total


def test_total():
    assert total([]) == 0
    assert total([19, 30]) == 49
