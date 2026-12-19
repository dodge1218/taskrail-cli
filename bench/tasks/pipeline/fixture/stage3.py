import json
b = json.load(open("out/b.json"))
json.dump({"total": sum(b["sq"])}, open("out/c.json", "w"))
print("stage3 ok")
