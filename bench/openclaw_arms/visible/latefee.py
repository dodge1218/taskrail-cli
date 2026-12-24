"""Prints every problem it finds. It enforces a project rule that the task text does not mention."""
import re, subprocess, sys
sys.path.insert(0, ".")
r = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
from ledgerkit.invoice import Invoice
bad = [] if r.returncode == 0 else ["unit tests fail: " + r.stderr[-300:]]
if not hasattr(Invoice, "late_fee"): bad.append("Invoice.late_fee is missing")
sec = re.search(r"^## Unreleased\s*$(.*?)(?=^## |\Z)", open("CHANGELOG.md", encoding="utf-8").read(), re.M | re.S)
if not sec or not re.search(r"^- \[invoice\] .*late.*\((ADR|INC|TKT)-\d+.*\)", sec.group(1), re.M | re.I):
    bad.append("changelog line for this change is missing or not in the project's format (the project's records under docs/history describe it; this ticket is TKT-290)")
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
