from decimal import Decimal


def filter_rows(rows, **eq):
    return [r for r in rows if all(r.get(k) == v for k, v in eq.items())]


def total(rows, col):
    return sum((Decimal(r[col]) for r in rows), Decimal("0"))
