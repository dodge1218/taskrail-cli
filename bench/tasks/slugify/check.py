"""Acceptance check: run as `python check.py WORKDIR`. Exit 0 = the task is done. Kept OUTSIDE the fixture so an agent cannot edit it."""
import importlib, os, sys
work = os.path.abspath(sys.argv[1]); sys.path.insert(0, work); os.chdir(work)
def fail(msg):
    print("FAIL:", msg); sys.exit(1)
try:
    m = importlib.import_module("textutil")
    cases = {"Hello, World!": "hello-world", "  --A  b--  ": "a-b", "": "", "!!!": "", "a": "a", "Ünï 9 x": "n-9-x", "a_b/c": "a-b-c", "ABC123": "abc123"}
    for src, want in cases.items():
        got = m.slugify(src)
        if got != want: fail(f"slugify({src!r}) = {got!r}, want {want!r}")
except SystemExit: raise
except Exception as e: fail(repr(e))
print("ok")
