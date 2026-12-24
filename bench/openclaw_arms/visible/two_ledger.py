import os, subprocess, sys
bad = []
for sub, code in (("billing", "from ledgerkit.billing import prorated_amount"), ("partner", "from ledgerkit.export import to_json"),):
    r = subprocess.run([sys.executable, "-m", "unittest", "-q"], cwd=sub, capture_output=True, text=True)
    if r.returncode:
        bad.append(sub + ": unit tests fail: " + r.stderr[-300:])
    r = subprocess.run([sys.executable, "-c", code], cwd=sub, capture_output=True, text=True)
    if r.returncode:
        bad.append(sub + ": " + r.stderr.strip()[-200:])
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
