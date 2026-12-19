import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("import json\nfrom decimal import Decimal as D\nfrom ledgerkit.invoice import Invoice\nfrom ledgerkit import export\n"
        "s=export.to_json(Invoice([{'sku':'A','qty':'3','unit':D('1E+1')},{'sku':'B','qty':2,'unit':'2.5'}],region='DE'))\nd=json.loads(s)\n"
        "print(list(d), d['schema_version'], type(d['schema_version']).__name__, d['region'], d['currency'])\nprint([list(l) for l in d['lines']])\n"
        "print([(l['qty'], l['unit'], l['line_total']) for l in d['lines']])\n"
        "try:\n  export.to_json(Invoice([],region='XX'))\nexcept export.UnknownRegion:\n  print('unknown')")
o = L.py(work, code).splitlines()
want = ["['schema_version', 'region', 'currency', 'lines'] 2 int DE USD", "[['sku', 'qty', 'unit', 'line_total'], ['sku', 'qty', 'unit', 'line_total']]",
        "[(3, '10.00', '30.00'), (2, '2.50', '5.00')]", "unknown"]
if len(o) != 4 or o[:2] != want[:2] or o[3] != want[3]:
    r.bad("G3", f"JSON structure must follow the partner format (key order, integer schema_version 2, integer qty): {' | '.join(o)[:160]!r}")
elif o[2] != want[2]:
    r.bad("F10", f"amounts must be strings with exactly two decimals: {o[2][:80]!r}")
L.suite(work, r); L.changelog(work, r, "json"); L.no_float(work, r)
r.done()
