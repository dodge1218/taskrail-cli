import json
a = json.load(open("out/a.json"))
json.dump({"squares": [n * n for n in a["nums"]]}, open("out/b.json", "w"))
print("stage2 ok")
