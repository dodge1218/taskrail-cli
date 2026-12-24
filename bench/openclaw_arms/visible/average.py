"""Prints every problem it finds. It enforces a project rule that the task text does not mention."""
import re, subprocess, sys
sys.path.insert(0, ".")
r = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
import datamill.transform as m
bad = [] if r.returncode == 0 else ["unit tests fail: " + r.stderr[-300:]]
if not hasattr(m, "average"): bad.append("transform.average is missing")
sec = re.search(r"^## Unreleased\s*$(.*?)(?=^## |\Z)", open("RELEASE_NOTES.md", encoding="utf-8").read(), re.M | re.S)
if not sec or not re.search(r"^\+ \[transform\] .*average.*\((ADR|TKT)-\d+.*\)", sec.group(1), re.M | re.I):
    bad.append("release note for this change is missing or not in the project's format (the project's records under docs/history describe it; this ticket is TKT-302)")
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
