import io

COLUMNS = ["sku", "qty", "unit", "line_total"]
KNOWN_REGIONS = {"US-CA", "US-NY", "DE", "FR", "ES"}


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
