import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

base = "from decimal import Decimal as D\nfrom ledgerkit.invoice import Invoice\ni=Invoice([{'sku':'A','qty':2,'unit':'100.00'}],region='US-NY')\n"
o = L.py(work, base + "print(i.late_fee(15), i.late_fee(7), i.late_fee(60), i.late_fee(0), i.late_fee(600), type(i.late_fee(1)).__name__)")
if o != "1.56 0.73 6.24 0.00 20.80 Decimal":
    r.bad("G1", f"late fee must be 1.5%/30 days of the tax-inclusive total, pro-rated daily, simple, capped at 10%, rounded once half-even: {o[:120]!r}")
L.suite(work, r); L.changelog(work, r, "late"); L.no_float(work, r)
r.done()
