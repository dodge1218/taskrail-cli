from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def D(x):
    return x if isinstance(x, Decimal) else Decimal(str(x))


def quantize(x):
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(x):
    return format(quantize(x), "f")
