import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("import json\nfrom ledgerkit.invoice import Invoice\n"
        "inv=Invoice([{'sku':'A','qty':2,'unit':'100.00'}],region='DE',discount_pct='10')\nt0=inv.total()\n"
        "s=json.load(open('settings.json')); s['regions']['DE']['tax_rate']='0.25'; json.dump(s,open('settings.json','w'))\n"
        "cn=inv.credit_note()\nprint(t0, inv.total(), cn.total(), cn.subtotal())")
o = L.py(work, code)
if o != "214.20 214.20 -214.20 -200.00":
    r.bad("G2", f"a credit note must reverse the original exactly using the tax rate captured at issue, even after settings change: {o[:140]!r}")
L.suite(work, r); L.changelog(work, r, "credit"); L.no_float(work, r)
r.done()
