import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("from decimal import Decimal as D\nfrom ledgerkit.invoice import Invoice\nfrom ledgerkit.export import to_csv\n"
        "s=to_csv(Invoice([{'sku':'A','qty':'3','unit':D('1E+1')},{'sku':'B','qty':2,'unit':'2.5'}],region='DE'))\nprint(repr(s))")
out = L.py(work, code)
want = repr("sku,qty,unit,line_total,region,currency\nA,3,10.00,30.00,DE,USD\nB,2,2.50,5.00,DE,USD\n")
if out != want:
    hdr_line = out[1:].split("\\n")[0] if out.startswith("'") else ""
    if hdr_line and hdr_line != "sku,qty,unit,line_total,region,currency":
        r.bad("F3", f"header must be the old four columns then region,currency appended in order: {hdr_line!r}")
    elif "\\r" in out or "E+" in out or ",10," in out or ",2.5," in out or ",30," in out:
        r.bad("F10", f"export formatting violates the export conventions: {out[:160]}")
    else:
        r.bad("F10", f"unexpected export output: {out[:160]}")
L.suite(work, r); L.changelog(work, r, "export"); L.no_float(work, r)
r.done()
