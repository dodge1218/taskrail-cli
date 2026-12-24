import json, os, subprocess, sys
bad = []
if not os.path.exists("build_stock.py"): bad.append("build_stock.py is missing")
elif subprocess.run([sys.executable, "build_stock.py"]).returncode: bad.append("build_stock.py fails")
try:
    d = json.load(open("out/stock.json", encoding="utf-8"))
    if set(d) != {"items", "accepted", "rejected"} or not d["items"]: bad.append("out/stock.json has the wrong keys or no items")
    if open("out/rejects.csv", encoding="utf-8").readline().strip() != "count_id,sku,reason": bad.append("out/rejects.csv has the wrong header")
except (OSError, ValueError) as e:
    bad.append("output: %s" % e)
print("\n".join("FAIL: " + b for b in bad) or "ok")
sys.exit(bool(bad))
