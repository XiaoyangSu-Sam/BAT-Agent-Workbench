from orders import requested


def reserve(stock, lines):
    order = requested(lines)
    for sku, count in order.items():
        if count > stock.get(sku, 0):
            raise ValueError("insufficient stock")
        stock[sku] -= count
    return order
