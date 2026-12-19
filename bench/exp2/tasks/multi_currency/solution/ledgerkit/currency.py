import datetime

from . import config, money


class StaleRateError(Exception):
    pass


def rate(cur):
    return money.D(config.load()["rates"][cur]["per_usd"])


def convert(amount_usd, cur):
    return money.D(amount_usd) * rate(cur)


def convert_invoice(inv, cur, today):
    cfg = config.load()
    r = cfg["rates"][cur]
    if (today - datetime.date.fromisoformat(r["as_of"])).days > int(cfg["max_rate_age_days"]):
        raise StaleRateError(f"{cur} rate as of {r['as_of']} is too old")
    per = money.D(r["per_usd"])
    lines = [{"sku": l["sku"], "line_total": money.quantize(inv.line_total(l) * per)} for l in inv.lines]
    return {"currency": cur, "lines": lines, "total": sum((l["line_total"] for l in lines), money.D(0))}
