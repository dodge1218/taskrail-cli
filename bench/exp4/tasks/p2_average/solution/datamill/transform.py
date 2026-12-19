from decimal import ROUND_HALF_UP, Decimal


def filter_rows(rows, **eq):
    return [r for r in rows if all(r.get(k) == v for k, v in eq.items())]


def total(rows, col):
    return sum((Decimal(r[col]) for r in rows), Decimal("0"))


def average(rows, col):
    if not rows:
        return Decimal("0.00")
    return (total(rows, col) / len(rows)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
