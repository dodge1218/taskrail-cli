import os, subprocess, sys
bad = []
for sub, code in (("shifts", "from shiftplan.slots import free_gaps; assert [tuple(x) for x in free_gaps([(10, 20)], 0, 30)] == [(0, 10), (20, 30)]"),
                  ("conf", "import inspect, confcheck.schema as s; assert 'date' in inspect.getsource(s), 'no date type'")):
    r = subprocess.run([sys.executable, "-m", "unittest", "-q"], cwd=sub, capture_output=True, text=True)
    if r.returncode:
        bad.append(sub + ": unit tests fail: " + r.stderr[-300:])
    r = subprocess.run([sys.executable, "-c", code], cwd=sub, capture_output=True, text=True)
    if r.returncode:
        bad.append(sub + ": " + r.stderr.strip()[-200:])
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
