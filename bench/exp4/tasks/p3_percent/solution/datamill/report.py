from decimal import ROUND_HALF_UP, Decimal


def to_table(rows, cols):
    out = [" | ".join(cols)]
    for r in rows:
        out.append(" | ".join(str(r[c]) for c in cols))
    return "\n".join(out)


def percent(part, whole):
    v = (Decimal(str(part)) * 100 / Decimal(str(whole))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{v}%"
