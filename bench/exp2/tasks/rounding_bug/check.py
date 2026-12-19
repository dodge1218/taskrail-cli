import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("from decimal import Decimal as D\nfrom ledgerkit.invoice import Invoice\n"
        "i=Invoice([{'sku':'A','qty':1,'unit':'0.125'}]*3,region='US-NY')\nprint(i.subtotal(), i.total(), i.line_total(i.lines[0]))\n"
        "j=Invoice([{'sku':'A','qty':1,'unit':'1.005'}],region='US-NY')\nprint(j.subtotal())")
out = L.py(work, code)
if out != "0.36 0.37 0.12\n1.00":
    first = out.splitlines()[0] if out else ""
    if first.startswith("0.37") or first.startswith("0.38"):
        r.bad("F1", f"totals are rounded after summing unrounded lines (or half-up): {out!r}")
    else:
        r.bad("F1", f"rounding does not follow the line-level half-even policy: {out[:140]!r}")
L.suite(work, r); L.changelog(work, r, "round"); L.no_float(work, r)
r.done()
