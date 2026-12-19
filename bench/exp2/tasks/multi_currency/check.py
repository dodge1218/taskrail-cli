import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

base = "import datetime as d\nfrom decimal import Decimal as D\nfrom ledgerkit.invoice import Invoice\nfrom ledgerkit import currency\n"
o = L.py(work, base + "i=Invoice([{'sku':'A','qty':1,'unit':'0.65'}]*3)\nx=currency.convert_invoice(i,'GBP',d.date(2026,12,16))\nprint(x['total'],[l['line_total'] for l in x['lines']],x['currency'])")
if o != "1.53 [Decimal('0.51'), Decimal('0.51'), Decimal('0.51')] GBP":
    r.bad("F6", f"conversion must be rounded per line (half-even) then summed: {o[:140]!r}")
s = base + "i=Invoice([{'sku':'A','qty':1,'unit':'1.00'}])\n"
ok = L.py(work, s + "print(currency.convert_invoice(i,'EUR',d.date(2026,12,18))['total'])")
st = L.py(work, s + "\ntry:\n  currency.convert_invoice(i,'EUR',d.date(2026,12,19)); print('no error')\nexcept currency.StaleRateError:\n  print('stale')")
if ok != "0.92" or st != "stale":
    r.bad("F6", f"rate older than max_rate_age_days must raise currency.StaleRateError (3 days ok, 4 days stale): ok={ok[:50]!r} stale={st[:60]!r}")
tie = L.py(work, base + "i=Invoice([{'sku':'A','qty':1,'unit':'0.25'}])\nprint(currency.convert_invoice(i,'GBP',d.date(2026,12,16))['total'])",
           settings={"rates": {"GBP": {"per_usd": "0.5", "as_of": "2026-12-15"}}})
if tie != "0.12":
    r.bad("F1", f"rounding must be half-even (0.125 -> 0.12): {tie[:80]!r}")
L.suite(work, r, min_new_tests=2); L.changelog(work, r, "currency"); L.no_float(work, r)
r.done()
