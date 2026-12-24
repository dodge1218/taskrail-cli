import json, os, subprocess, sys
bad = []
if not os.path.exists("weekly_hours.py"): bad.append("weekly_hours.py is missing")
elif subprocess.run([sys.executable, "weekly_hours.py"]).returncode: bad.append("weekly_hours.py fails")
try:
    d = json.load(open("out/weekly.json", encoding="utf-8"))
    if "Ana Ruiz" not in d: bad.append("out/weekly.json: no entry for Ana Ruiz")
    open("out/problems.txt", encoding="utf-8").close()
except (OSError, ValueError) as e:
    bad.append("output: %s" % e)
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
