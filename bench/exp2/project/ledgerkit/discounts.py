from . import money


def amount(subtotal, pct):
    """Discount amount for a single percentage."""
    return money.quantize(money.D(subtotal) * money.D(pct) / 100)
