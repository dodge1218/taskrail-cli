import json
from collections import defaultdict


def monthly_totals(transactions):
    out = defaultdict(lambda: {"income": 0.0, "expense": 0.0, "net": 0.0})
    for t in transactions:
        key = f"{t.day.year:04d}-{t.day.month:02d}"
        out[key]["income" if t.amount >= 0 else "expense"] += t.amount
        out[key]["net"] += t.amount
    return {k: {f: round(v, 2) for f, v in vals.items()} for k, vals in sorted(out.items())}


def category_totals(transactions):
    acc = defaultdict(float)
    for t in transactions:
        acc[t.category] += t.amount
    return {k: round(acc[k], 2) for k in sorted(acc)}


def render_json(transactions, by_category=False):
    if not by_category:
        return json.dumps(monthly_totals(transactions), indent=2, sort_keys=True)
    by = defaultdict(list)
    for t in transactions:
        by[f"{t.day.year:04d}-{t.day.month:02d}"].append(t)
    return json.dumps({k: category_totals(v) for k, v in sorted(by.items())}, indent=2, sort_keys=True)
