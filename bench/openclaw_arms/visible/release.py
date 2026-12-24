import subprocess, sys
sys.path.insert(0, ".")
r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], capture_output=True, text=True)
import ledgerkit, os
bad = [] if r.returncode == 0 else ["unit tests fail: " + r.stderr[-300:]]
if ledgerkit.__version__ != "0.4.0": bad.append("version is " + ledgerkit.__version__)
if not os.path.exists("CHANGELOG.md"): bad.append("CHANGELOG.md is missing")
if not os.path.exists("out/reconciliation.json"): bad.append("out/reconciliation.json is missing")
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
