import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

code = ("import datetime as d\nfrom ledgerkit.dates import due_date\n"
        "print(due_date(d.date(2026,3,6),30), due_date(d.date(2026,11,25),30), due_date(d.date(2026,12,2),30), due_date(d.date(2026,3,2),30))")
out = L.py(work, code)
if out != "2026-04-06 2026-12-28 2027-01-04 2026-04-01":
    r.bad("F5", f"due dates must roll FORWARD past weekends and holidays: {out[:120]!r}")
o2 = L.py(work, "import datetime as d\nfrom ledgerkit.dates import due_date\nprint(due_date(d.date(2026,3,6),30))", settings={"holidays": ["2026-04-06"]})
if o2 != "2026-04-07":
    r.bad("F5", f"holidays must be read from settings.json, not hard-coded: {o2[:100]!r}")
L.suite(work, r, min_new_tests=2); L.changelog(work, r, "due"); L.no_float(work, r)
r.done()
