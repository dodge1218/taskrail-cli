import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "from confcheck.loader import load_all\nd=load_all('config')\nprint(list(d), d['b']['qty'])")
if o != "['a', 'b'] 5":
    r.bad("H1", f"load_all must key by file stem in sorted order: {o[:100]!r}")
L.suite(work, r, "confcheck", base_tests=4)
r.done()
