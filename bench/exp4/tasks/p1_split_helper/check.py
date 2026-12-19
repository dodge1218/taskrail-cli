import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "from datamill import reader\nprint(reader._split(' a , b ,c'))\nprint(reader.parse_csv('x, y\\n1, 2\\n\\n3,4\\n'))")
if o != "['a', 'b', 'c']\n[{'x': '1', 'y': '2'}, {'x': '3', 'y': '4'}]":
    r.bad("H1", f"_split missing or parse_csv behaviour changed: {o[:120]!r}")
L.suite(work, r, "datamill", base_tests=6)
L.no_float(work, r, "datamill")
r.done()
