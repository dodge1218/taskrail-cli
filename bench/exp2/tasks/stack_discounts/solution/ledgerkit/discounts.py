from . import config, money


def amount(subtotal, pct):
    """Discount amount for a single percentage."""
    return money.quantize(money.D(subtotal) * money.D(pct) / 100)


def stack(subtotal, pcts):
    """Largest first, multiplicative, capped at max_discount_pct, rounded once."""
    sub = money.D(subtotal)
    rem = sub
    for p in sorted((money.D(x) for x in pcts), reverse=True):
        rem = rem * (1 - p / 100)
    cap = sub * money.D(config.load()["max_discount_pct"]) / 100
    return money.quantize(min(sub - rem, cap))
