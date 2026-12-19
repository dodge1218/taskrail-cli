import io
import json

from . import money

COLUMNS = ["sku", "qty", "unit", "line_total"]
KNOWN_REGIONS = {"US-CA", "US-NY", "DE", "FR"}


class UnknownRegion(ValueError):
    pass


def to_csv(inv):
    if inv.region not in KNOWN_REGIONS:
        raise UnknownRegion(inv.region)
    out = io.StringIO()
    out.write(",".join(COLUMNS) + "\n")
    for l in inv.lines:
        out.write(",".join([str(l["sku"]), str(l["qty"]), str(l["unit"]), str(inv.line_total(l))]) + "\n")
    return out.getvalue()


def to_json(inv):
    if inv.region not in KNOWN_REGIONS:
        raise UnknownRegion(inv.region)
    lines = [{"sku": str(l["sku"]), "qty": int(money.D(l["qty"])), "unit": money.fmt(l["unit"]), "line_total": money.fmt(inv.line_total(l))} for l in inv.lines]
    return json.dumps({"schema_version": 2, "region": inv.region, "currency": "USD", "lines": lines})
