import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("import datetime as d\nfrom ledgerkit.billing import prorated_amount as p\n"
        "print(p('30.00', d.date(2026,2,15), d.date(2026,2,20)), p('30.00', d.date(2026,1,16), d.date(2026,1,20)), p(30, d.date(2026,3,1), d.date(2026,3,9)))")
o = L.py(work, code)
if o != "15.00 15.48 30.00":
    r.bad("G5", f"proration uses actual days in the issue month, start day inclusive, rounded once: {o[:100]!r}")
L.suite(work, r, min_new_tests=2); L.changelog(work, r, "prorat"); L.no_float(work, r)
r.done()
