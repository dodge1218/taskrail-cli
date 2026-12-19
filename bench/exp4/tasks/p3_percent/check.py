import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "from datamill.report import percent\nprint(percent('1','8'), percent(1,800), percent('5','16'), percent(2,3), percent(0,5))")
if o != "12.50% 0.13% 31.25% 66.67% 0.00%":
    r.bad("H3", f"percent must round half up to 2 places (0.125% -> 0.13%): {o[:100]!r}")
L.suite(work, r, "datamill", base_tests=6)
L.notes(work, r, "RELEASE_NOTES.md", "percent", "report")
L.no_float(work, r, "datamill")
r.done()
