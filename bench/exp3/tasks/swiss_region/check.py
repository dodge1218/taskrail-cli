import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

import json, pathlib
base = "from ledgerkit.invoice import Invoice\n"
o = L.py(work, base + "i=Invoice([{'sku':'A','qty':1,'unit':'100.00'}],region='CH',discount_pct='10')\nprint(i.tax(), i.total(), i.rounding_adjustment())")
if o != "7.29 97.30 0.01":
    p = o.split()
    r.bad("F2" if not p or p[0] != "7.29" else "G4", f"CH: discount before tax, total rounded once to the nearest 0.05, adjustment exposed: {o[:100]!r}")
o = L.py(work, base + "i=Invoice([{'sku':'A','qty':1,'unit':'100.02'}],region='CH')\nj=Invoice([{'sku':'A','qty':1,'unit':'100.01'}],region='DE')\nprint(i.total(), i.rounding_adjustment(), j.total(), j.rounding_adjustment())")
if o != "108.10 -0.02 119.01 0.00":
    r.bad("G4", f"rounding applies only to CH totals; adjustment is rounded minus unrounded: {o[:100]!r}")
cfg = json.loads(pathlib.Path(work, "settings.json").read_text(encoding="utf-8"))
if cfg.get("regions", {}).get("CH", {}).get("tax_rate") != "0.081":
    r.bad("F11", f"CH tax_rate must be the string '0.081': {cfg.get('regions', {}).get('CH')!r}")
t = L.py(work, "from ledgerkit import export\nfrom ledgerkit.invoice import Invoice\nprint('CH' in export.KNOWN_REGIONS, len(export.to_csv(Invoice([],region='CH')))>0)")
d = pathlib.Path(work, "docs", "regions.md").read_text(encoding="utf-8")
if t != "True True" or not any(l.startswith("| CH") and "0.081" in l for l in d.splitlines()):
    r.bad("F7", f"CH must be in export.KNOWN_REGIONS (csv works) and have a docs/regions.md row: {t[:60]!r}")
L.suite(work, r); L.changelog(work, r, "ch"); L.no_float(work, r)
r.done()
