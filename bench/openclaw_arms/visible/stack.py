import subprocess, sys
sys.path.insert(0, ".")
r = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
from ledgerkit.invoice import Invoice
bad = [] if r.returncode == 0 else ["unit tests fail: " + r.stderr[-300:]]
try:
    Invoice([{"sku": "A", "qty": 1, "unit": "200.00"}], region="US-NY", discount_pct=["10", "5"]).discount()
except Exception as e:
    bad.append("a list of percentages is not accepted: %r" % e)
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
