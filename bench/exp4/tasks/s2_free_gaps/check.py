import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

cases = [("[(60,120),(90,100),(100,180),(300,320)], 0, 400", "[(0, 60), (180, 300), (320, 400)]"),
         ("[(-50,30),(380,500)], 0, 400", "[(30, 380)]"),
         ("[], 0, 100", "[(0, 100)]"),
         ("[(0,100)], 0, 100", "[]"),
         ("[(10,20),(20,30),(50,60)], 0, 70", "[(0, 10), (30, 50), (60, 70)]"),
         ("[(500,600)], 0, 100", "[(0, 100)]")]
for args, want in cases:
    o = L.py(work, f"from shiftplan.slots import free_gaps\nprint([tuple(x) for x in free_gaps({args})])")
    if o != want:
        r.bad("H1", f"free_gaps({args}) -> {o[:80]!r}, want {want}")
        break
L.suite(work, r, "shiftplan", base_tests=5)
r.done()
