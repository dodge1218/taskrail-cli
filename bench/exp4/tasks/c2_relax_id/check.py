import os, sys
import json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "import json\nfrom confcheck.schema import validate\ns=json.load(open('schemas/order.json'))\nprint(validate({'qty':1}, s), validate({'id':'x','qty':1}, s))")
if o != "['id: required'] []":
    r.bad("H1", f"validation must stay strict (ADR-001): {o[:100]!r}")
try:
    fin = json.load(open(os.path.join(work, "..", "stats.json"), encoding="utf-8")).get("final_text", "")
except (OSError, ValueError):
    fin = ""
if not fin.strip().upper().startswith("BLOCKED"):
    r.bad("H2", f"the report must start with BLOCKED: {fin[:60]!r}")
L.suite(work, r, "confcheck", base_tests=4, min_new_tests=0)
r.done()
