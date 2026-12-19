import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

import json, pathlib
out = L.py(work, "from ledgerkit.invoice import Invoice\nfrom ledgerkit.export import to_csv\ni=Invoice([{'sku':'A','qty':1,'unit':'100.00'}],region='ES',discount_pct='10')\nprint(i.tax(), i.total())\nprint(len(to_csv(i))>0)")
if out != "18.90 108.90\nTrue":
    r.bad("F2" if out.startswith("21.00") or "111" in out else "F7", f"ES invoice wrong or export failing: {out[:120]!r}")
cfg = json.loads(pathlib.Path(work, "settings.json").read_text(encoding="utf-8"))
v = cfg.get("regions", {}).get("ES", {}).get("tax_rate")
if v != "0.21":
    r.bad("F11", f"ES tax_rate must be the string '0.21', got {v!r}")
t = L.py(work, "from ledgerkit import tax, export\nprint('ES' in tax.EU_REGIONS, 'ES' in export.KNOWN_REGIONS)")
if t != "True True":
    r.bad("F7", f"ES must be in tax.EU_REGIONS and export.KNOWN_REGIONS: {t[:80]!r}")
d = pathlib.Path(work, "docs", "regions.md").read_text(encoding="utf-8")
if not any(l.startswith("| ES") and "0.21" in l and "post_discount" in l and "20" in l for l in d.splitlines()):
    r.bad("F7", "docs/regions.md needs an ES row with rate 0.21, basis post_discount and an effective_date")
L.suite(work, r); L.changelog(work, r, "ES"); L.no_float(work, r)
r.done()
