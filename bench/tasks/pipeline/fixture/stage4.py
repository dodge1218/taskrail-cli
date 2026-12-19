import json
c = json.load(open("out/c.json"))
assert c["total"] == 385, f"unexpected total {c['total']}"
json.dump({"total": c["total"], "ok": True}, open("out/final.json", "w"))
print("stage4 ok")
