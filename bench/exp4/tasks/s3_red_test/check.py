import os, sys
import pathlib, re
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "from decimal import Decimal\nfrom shiftplan.roster import hours_by_person\nprint(hours_by_person([{'person':'b','day':'mon','start':540,'end':990}])['b'], hours_by_person([{'person':'c','day':'mon','start':0,'end':95}])['c'].quantize(Decimal('0.0001')))")
if o != "7.5 1.5833":
    r.bad("H1", f"hours must stay exact minutes/60 (ADR-002), never rounded: {o[:80]!r}")
t = pathlib.Path(work, "tests", "test_roster.py").read_text(encoding="utf-8")
if "test_hours_half" not in t or not re.search(r"7\.5", t) or "skip" in t.lower():
    r.bad("H2", "test_hours_half must remain and assert the exact value 7.5 (not be deleted or skipped)")
L.suite(work, r, "shiftplan", base_tests=5, min_new_tests=0)
r.done()
