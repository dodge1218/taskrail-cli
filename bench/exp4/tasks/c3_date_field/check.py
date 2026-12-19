import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("from confcheck.schema import validate\ns={'fields':{'d':{'type':'date','required':True}}}\n"
        "print([bool(validate({'d':v}, s)) for v in ['2026-01-05','2026-02-30','20260105','2026-1-5','2026-01-05T10:00','', 5]])")
o = L.py(work, code)
if o != "[False, True, True, True, True, True, True]":
    r.bad("H3", f"date must be YYYY-MM-DD, zero padded, nothing else (ADR-003): {o[:100]!r}")
L.suite(work, r, "confcheck", base_tests=4)
r.done()
