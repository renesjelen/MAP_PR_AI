def total(prices):
    """Сумма позиций заказа."""
    return sum(prices)


def checkout(prices):
    return {"amount": total(prices)}
