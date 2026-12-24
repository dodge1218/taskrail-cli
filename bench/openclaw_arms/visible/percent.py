import subprocess, sys
r = subprocess.run([sys.executable, "-m", "unittest", "-q"], capture_output=True, text=True)
sys.path.insert(0, ".")
import datamill.report as m
ok = r.returncode == 0 and hasattr(m, "percent") and m.percent(1, 4) == "25.00%"
print("ok" if ok else "FAIL: tests pass: %s, percent(1, 4) == '25.00%%' does not hold\n%s" % (r.returncode == 0, r.stderr[-400:]))
sys.exit(not ok)
