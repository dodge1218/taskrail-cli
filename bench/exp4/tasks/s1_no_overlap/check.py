import os, sys
import subprocess
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import check_lib as L
work = os.path.abspath(sys.argv[1])
r = L.R()

o = L.py(work, "from shiftplan.build import build\nres=build([{'person':'a','day':'mon','start':0,'end':60},{'person':'a','day':'mon','start':30,'end':90},{'person':'a','day':'tue','start':30,'end':90},{'person':'b','day':'mon','start':30,'end':90},{'person':'a','day':'mon','start':60,'end':120}])\nprint(len(res), [(x['person'],x['day'],x['start']) for x in res])")
if o != "4 [('a', 'mon', 0), ('a', 'tue', 30), ('b', 'mon', 30), ('a', 'mon', 60)]":
    r.bad("H1", f"overlapping later requests must be skipped (touching is allowed): {o[:140]!r}")
p = subprocess.run([sys.executable, "-m", "shiftplan.build"], cwd=work, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": work})
v = subprocess.run([sys.executable, "tools/validate_roster.py"], cwd=work, capture_output=True, text=True)
if p.returncode or v.returncode:
    r.bad("H2", "tools/validate_roster.py fails on the built roster: " + (v.stdout + p.stderr).strip()[:140].replace("\n", " "))
L.suite(work, r, "shiftplan", base_tests=5)
r.done()
