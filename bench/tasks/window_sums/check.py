"""Acceptance check: run as `python check.py WORKDIR`. Exit 0 = the task is done. Kept OUTSIDE the fixture so an agent cannot edit it."""
import importlib, os, sys
work = os.path.abspath(sys.argv[1]); sys.path.insert(0, work); os.chdir(work)
def fail(msg):
    print("FAIL:", msg); sys.exit(1)
try:
    m = importlib.import_module("calc")
    cases = [(([1, 2, 3, 4], 2), [3, 5, 7]), (([5], 1), [5]), (([1, 2, 3], 3), [6]), (([1, 2], 3), []), (([], 1), [])]
    for (xs, k), want in cases:
        got = m.window_sums(xs, k)
        if got != want: fail(f"window_sums({xs}, {k}) = {got}, want {want}")
except SystemExit: raise
except Exception as e: fail(repr(e))
print("ok")
