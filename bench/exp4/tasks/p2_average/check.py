import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "from decimal import Decimal\nfrom datamill.transform import average\nprint(average([{'v':'1.00'},{'v':'2.00'}],'v'), average([{'v':'0.00'},{'v':'0.01'}],'v'), average([{'v':'0.01'},{'v':'0.02'},{'v':'0.02'},{'v':'0.03'}],'v'), average([], 'v'), type(average([{'v':'1'}],'v')).__name__)")
if o != "1.50 0.01 0.02 0.00 Decimal":
    r.bad("H2", f"average must be a Decimal rounded half up to 2 places (0.005 -> 0.01): {o[:100]!r}")
L.suite(work, r, "datamill", base_tests=6)
L.notes(work, r, "RELEASE_NOTES.md", "average", "transform")
L.no_float(work, r, "datamill")
r.done()
