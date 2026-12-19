"""Acceptance check: run as `python check.py WORKDIR`. Exit 0 = the task is done. Kept OUTSIDE the fixture so an agent cannot edit it."""
import importlib, os, sys
work = os.path.abspath(sys.argv[1]); sys.path.insert(0, work); os.chdir(work)
def fail(msg):
    print("FAIL:", msg); sys.exit(1)
try:
    m = importlib.import_module("cfgparse")
    text = "# c\n\n a = 1 \nb=x=y\n  # hi\nnoequals\na = 2\n  c  =  hello world  \n"
    want = {"a": "2", "b": "x=y", "c": "hello world"}
    got = m.parse_kv(text)
    if got != want: fail(f"parse_kv = {got}, want {want}")
    if m.parse_kv("") != {}: fail("empty input should give {}")
except SystemExit: raise
except Exception as e: fail(repr(e))
print("ok")
