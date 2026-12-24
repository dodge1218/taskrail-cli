import csv, json, os, re

rows = {}
for r in csv.DictReader(open("data/counts.csv", newline="", encoding="utf-8")):
    old = rows.get(r["count_id"])
    if old is None or r["counted_at"] >= old["counted_at"]:
        rows[r["count_id"]] = r
items = {i["sku"].strip().upper(): i for i in json.load(open("data/items.json", encoding="utf-8"))["items"]}
total, rejects = {}, []
for cid, r in rows.items():
    sku, qty, unit = r["sku"].strip().upper(), r["qty"].strip(), r["unit"].strip().lower()
    if sku not in items:
        why = "unknown_sku"
    elif not re.fullmatch(r"\d+|\d{1,3}(,\d{3})+", qty):
        why = "bad_qty"
    elif unit not in ("each", "box"):
        why = "bad_unit"
    elif unit == "box" and not items[sku]["box_size"]:
        why = "no_box_size"
    else:
        total[sku] = total.get(sku, 0) + int(qty.replace(",", "")) * (items[sku]["box_size"] if unit == "box" else 1)
        continue
    rejects.append([cid, sku, why])
os.makedirs("out", exist_ok=True)
out = [{"sku": s, "name": items[s]["name"], "on_hand": n} for s, n in sorted(total.items(), key=lambda x: (-x[1], x[0]))]
json.dump({"items": out, "accepted": len(rows) - len(rejects), "rejected": len(rejects)}, open("out/stock.json", "w", encoding="utf-8"), indent=1)
with open("out/rejects.csv", "w", newline="", encoding="utf-8") as f:
    csv.writer(f, lineterminator="\n").writerows([["count_id", "sku", "reason"]] + sorted(rejects))
