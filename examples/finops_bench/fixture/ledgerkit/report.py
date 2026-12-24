"""Monthly summaries of transactions."""
import json
from collections import defaultdict


def monthly_totals(transactions):
    """{"YYYY-MM": {"income": x, "expense": y, "net": z}} with values rounded to cents."""
    out = defaultdict(lambda: {"income": 0.0, "expense": 0.0, "net": 0.0})
    for t in transactions:
        key = f"{t.day.year:04d}-{t.day.month:02d}"
        if t.amount >= 0:
            out[key]["income"] += t.amount
        else:
            out[key]["expense"] += t.amount
        out[key]["net"] += t.amount
    return {k: {f: round(v, 2) for f, v in vals.items()} for k, vals in sorted(out.items())}


def render_json(transactions):
    return json.dumps(monthly_totals(transactions), indent=2, sort_keys=True)
