import io

from . import money

COLUMNS = ["sku", "qty", "unit", "line_total", "region", "currency"]
KNOWN_REGIONS = {"US-CA", "US-NY", "DE", "FR"}


class UnknownRegion(ValueError):
    pass


def to_csv(inv):
    if inv.region not in KNOWN_REGIONS:
        raise UnknownRegion(inv.region)
    out = io.StringIO()
    out.write(",".join(COLUMNS) + "\n")
    for l in inv.lines:
        out.write(",".join([str(l["sku"]), str(int(money.D(l["qty"]))), money.fmt(l["unit"]), money.fmt(inv.line_total(l)), inv.region, "USD"]) + "\n")
    return out.getvalue()
