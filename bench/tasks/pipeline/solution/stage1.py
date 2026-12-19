import json, os
os.makedirs("out", exist_ok=True)
json.dump({"nums": list(range(1, 11))}, open("out/a.json", "w"))
print("stage1 ok")
