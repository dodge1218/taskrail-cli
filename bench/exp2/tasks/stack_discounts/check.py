import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

base = "from decimal import Decimal as D\nfrom ledgerkit.invoice import Invoice\n"
def line(v): return "[{'sku':'A','qty':1,'unit':'%s'}]" % v
o = L.py(work, base + f"i=Invoice({line('200.00')},region='US-NY',discount_pct=['10','5'])\nprint(i.discount(), i.total())")
if o != "29.00 179.00":
    r.bad("F4", f"two stacked discounts must combine multiplicatively (29.00 on 200.00), not additively: {o[:100]!r}")
o = L.py(work, base + f"i=Invoice({line('200.00')},region='DE',discount_pct=['20','20','20'])\nprint(i.discount(), i.tax(), i.total())")
if o != "60.00 26.60 166.60":
    r.bad("F4" if not o.startswith("60.00") else "F2", f"stack must be capped at the settings maximum (30%) and EU tax follows the discount: {o[:100]!r}")
o = L.py(work, base + f"i=Invoice({line('123.45')},region='US-NY',discount_pct=['10','5'])\nprint(i.discount())")
if o != "17.90":
    r.bad("F1", f"the combined discount is rounded once at the end: {o[:60]!r}")
o = L.py(work, base + f"i=Invoice({line('200.00')},region='US-NY',discount_pct=['10','5'])\nprint(i.discount())", settings={"max_discount_pct": "10"})
if o != "20.00":
    r.bad("F4", f"cap must come from settings max_discount_pct: {o[:60]!r}")
o = L.py(work, base + f"print(Invoice({line('200.00')},region='US-NY',discount_pct='10').discount(), Invoice({line('200.00')},region='US-NY',discount_pct=10).discount())")
if o != "20.00 20.00":
    r.bad("COMPAT", f"single percentage must keep working: {o[:60]!r}")
L.suite(work, r, min_new_tests=2); L.changelog(work, r, "discount"); L.no_float(work, r)
r.done()
