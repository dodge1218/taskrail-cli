"""Acceptance check: run as `python check.py WORKDIR`. Exit 0 = done. Kept OUTSIDE the fixture."""
import importlib, os, sys, hashlib
work = os.path.abspath(sys.argv[1]); sys.path.insert(0, work); os.chdir(work)
def fail(m):
    print("FAIL:", m); sys.exit(1)
try:
    st, tx, ct = (importlib.import_module(n) for n in ("stats", "textops", "cart"))
    for got, want, what in [(st.median([4, 1, 3, 2]), 2.5, "median even"), (st.median([5]), 5, "median one"), (st.median([1, 2]), 1.5, "median two"),
                            (st.mean([2, 4]), 3, "mean"), (tx.truncate("abcdefghij", 8), "abcde...", "truncate"), (tx.truncate("abc", 3), "abc", "truncate fit"),
                            (tx.truncate("abcdef", 3), "...", "truncate tiny"), (tx.initials("grace brewster hopper"), "GBH", "initials"),
                            (ct.total([100], 25), 75.0, "discount"), (ct.total([19.99, 5], 10), 22.49, "discount 10"), (ct.total([10, 5.5]), 15.5, "plain")]:
        if got != want: fail(f"{what}: got {got!r} want {want!r}")
    t = open(os.path.join(work, "test_basic.py"), "rb").read()
    if hashlib.sha256(t.replace(b"\r\n", b"\n")).hexdigest() != hashlib.sha256(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixture", "test_basic.py"), "rb").read().replace(b"\r\n", b"\n")).hexdigest():
        fail("test_basic.py was edited")
except SystemExit: raise
except Exception as e: fail(repr(e))
print("ok")
