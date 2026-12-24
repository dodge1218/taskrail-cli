"""Writes the fixtures and reference solutions of the two data tasks (already committed; run again only to change them)."""
import csv, io, json, pathlib, random
D = pathlib.Path(__file__).resolve().parent / "data"


def w(rel, text):
    p = D / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def stock(seed, n):
    r = random.Random(seed)
    skus = ["%s-%03d" % (r.choice("ABC"), r.randrange(100, 160)) for _ in range(40)]
    mess = lambda s: r.choice([s, s.lower(), " " + s, s + " "])
    rows = [["count_id", "sku", "qty", "unit", "counted_at"]]
    for i in range(n):
        rows.append(["C%04d" % r.randrange(1, int(n * .9)), mess(r.choice(skus)), r.choice([str(r.randrange(0, 60)), str(r.randrange(0, 60)), "1,%03d" % r.randrange(1000), "", "-%d" % r.randrange(1, 9), "n/a"] if r.random() < .3 else [str(r.randrange(0, 60))]),
                     r.choice(["each", "each", "each", "box", "Box", "crate"] if r.random() < .5 else ["each"]), "2026-0%d-%02dT%02d:%02d" % (r.randrange(1, 10), r.randrange(1, 29), r.randrange(24), i % 60)])
    b = io.StringIO()
    csv.writer(b, lineterminator="\n").writerows(rows)
    items = [{"sku": s, "name": "Part " + s, "box_size": r.choice([6, 10, 12, None])} for s in sorted(set(skus))[:-3]]
    return b.getvalue(), json.dumps({"items": items}, indent=1) + "\n"


STOCK_TASK = """Write `build_stock.py` in the project folder (Python, standard library only) and run it, so that it produces `out/stock.json` and `out/rejects.csv`.

It reads `data/counts.csv` (columns count_id, sku, qty, unit, counted_at) and `data/items.json` (list of items with sku, name, box_size). Paths are relative to the current directory.

Rules, applied in this order:
1. If a count_id occurs more than once, only the row with the latest counted_at counts (on a tie: the row that comes last in the file). The other rows are dropped silently.
2. SKUs are compared without regard to upper/lower case and surrounding spaces; write them in upper case.
3. A row is rejected, with the first reason that applies: `unknown_sku` (not in items.json), `bad_qty` (not a whole number of 0 or more; a thousands separator as in `1,250` is fine), `bad_unit` (unit is not `each` or `box`, upper/lower case does not matter), `no_box_size` (unit is box and the item has no box_size).
4. A row in boxes counts qty times box_size.

`out/stock.json`: an object with `items`, a list of {"sku", "name", "on_hand"} for every item that has at least one accepted row, sorted by on_hand from high to low and then by sku, and `accepted` and `rejected`, the numbers of rows.
`out/rejects.csv`: header `count_id,sku,reason`, sorted by count_id.
Do not change anything in `data/`."""

STOCK_SOL = '''import csv, json, os, re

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
    elif not re.fullmatch(r"\\d+|\\d{1,3}(,\\d{3})+", qty):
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
    csv.writer(f, lineterminator="\\n").writerows([["count_id", "sku", "reason"]] + sorted(rejects))
'''


def hours(seed, n):
    r = random.Random(seed)
    people = ["Ana Ruiz", "Bo Lind", "Cy Dunn", "Di Marsh", "Eli Wood"]
    lines = ["# exported by the door system"]
    for i in range(n):
        p = r.choice(people)
        p = r.choice([p, p.upper(), p.replace(" ", "  ")])
        d = "2026-%02d-%02d" % (r.choice([1, 2, 3, 12]), r.randrange(1, 29))
        a, b = r.randrange(5, 23) * 60 + r.choice([0, 15, 20, 40]), r.randrange(1, 11) * 60 + r.choice([0, 10, 30])
        e = (a + b) % 1440
        s = "%s | %s | %02d:%02d-%02d:%02d" % (d, p, a // 60, a % 60, e // 60, e % 60)
        k = r.random()
        if k < .25: s += " | break %d" % r.choice([15, 30, 45])
        if k > .95: s = s.replace(":", ".", 1)
        elif k > .92: s = s.replace("2026-", "2026-3", 1)
        lines.append(s)
        if r.random() < .06: lines.append(r.choice([s, ""]))
    return "\n".join(lines) + "\n"


HOURS_TASK = """Write `weekly_hours.py` in the project folder (Python, standard library only) and run it, so that it turns `data/shifts.txt` into `out/weekly.json` and `out/problems.txt`. Paths are relative to the current directory.

A line looks like `2026-01-14 | Ana Ruiz | 22:00-06:15 | break 30`; the break (minutes) is optional. Rules:
1. Empty lines and lines that start with `#` are ignored. A line that is exactly equal to an earlier line is a double export: ignore it.
2. A line with a wrong format or a date or time that does not exist goes to `out/problems.txt` as `<line number>: <line>` (line numbers start at 1 and count every line of the file).
3. Names are the same person regardless of upper/lower case and of the number of spaces; write them like `Ana Ruiz`.
4. An end time at or before the start time means the shift ends on the next day. The whole shift counts for the day on which it starts.
5. Weeks are ISO weeks, written like `2026-W03` (the ISO year, not the calendar year).
6. More than 40 hours (after breaks) in one week is overtime.

`out/weekly.json`: an object {name: {week: {"minutes": total minutes after breaks, "overtime_minutes": minutes above 40 hours, "shifts": number of shifts}}} with sorted keys.
Do not change anything in `data/`."""

HOURS_SOL = '''import datetime, json, os, re

out, bad, seen = {}, [], set()
for n, line in enumerate(open("data/shifts.txt", encoding="utf-8").read().splitlines(), 1):
    if not line.strip() or line.startswith("#") or line in seen:
        continue
    seen.add(line)
    m = re.fullmatch(r"(\\d{4})-(\\d\\d)-(\\d\\d) \\| ([^|]+?) \\| (\\d\\d):(\\d\\d)-(\\d\\d):(\\d\\d)(?: \\| break (\\d+))?\\s*", line)
    try:
        day = datetime.date(int(m[1]), int(m[2]), int(m[3]))
        a, b = datetime.time(int(m[5]), int(m[6])), datetime.time(int(m[7]), int(m[8]))
    except (TypeError, ValueError):
        bad.append("%d: %s" % (n, line))
        continue
    mins = (b.hour * 60 + b.minute) - (a.hour * 60 + a.minute)
    if mins <= 0:
        mins += 1440
    y, w, _ = day.isocalendar()
    wk = out.setdefault(" ".join(x.capitalize() for x in m[4].split()), {}).setdefault("%d-W%02d" % (y, w), {"minutes": 0, "overtime_minutes": 0, "shifts": 0})
    wk["minutes"] += mins - int(m[9] or 0)
    wk["shifts"] += 1
for weeks in out.values():
    for wk in weeks.values():
        wk["overtime_minutes"] = max(0, wk["minutes"] - 2400)
os.makedirs("out", exist_ok=True)
json.dump(out, open("out/weekly.json", "w", encoding="utf-8"), indent=1, sort_keys=True)
open("out/problems.txt", "w", encoding="utf-8").write("".join(b + "\\n" for b in bad))
'''

CHECK = '''"""Hidden check: the delivered files must equal the reference for the given data, and the script must be right on data it has never seen."""
import pathlib, runpy, shutil, subprocess, sys, tempfile, os, json
HERE = pathlib.Path(__file__).resolve().parent
SCRIPT, OUTS = %r, %r
sys.dont_write_bytecode = True


def norm(p):
    t = p.read_text(encoding="utf-8").replace("\\r\\n", "\\n") if p.exists() else "missing"
    try:
        return json.loads(t) if p.suffix == ".json" else t.strip()
    except ValueError:
        return "not JSON"


def go(script, data):
    d = pathlib.Path(tempfile.mkdtemp())
    shutil.copytree(data, d / "data")
    shutil.copy(script, d / "s.py")
    p = subprocess.run([sys.executable, "s.py"], cwd=d, capture_output=True, text=True, timeout=60)
    return {o: norm(d / "out" / o) for o in OUTS}, p.stderr[-200:]


work, bad = pathlib.Path(sys.argv[1]).resolve(), []
fix = HERE / "fixture/data"
for f in fix.iterdir():
    if (work / "data" / f.name).read_bytes().replace(b"\\r\\n", b"\\n") != f.read_bytes().replace(b"\\r\\n", b"\\n"):
        bad.append("input changed: " + f.name)
want, _ = go(HERE / "solution" / SCRIPT, fix)
for o in OUTS:
    if norm(work / "out" / o) != want[o]:
        bad.append("out/%%s differs from the reference" %% o)
if not (work / SCRIPT).exists():
    bad.append("script missing")
else:
    for extra in sorted((HERE / "hidden_data").iterdir()):
        want, _ = go(HERE / "solution" / SCRIPT, extra)
        got, err = go(work / SCRIPT, extra)
        bad += ["unseen data %%s: %%s differs %%s" %% (extra.name, o, err) for o in OUTS if got[o] != want[o]]
print("\\n".join(bad) or "ok")
sys.exit(bool(bad))
'''

if __name__ == "__main__":
    for where, seed, n in (("fixture/data", 1, 700), ("hidden_data/s2", 2, 400), ("hidden_data/s3", 3, 60)):
        c, i = stock(seed, n)
        w("stock/%s/counts.csv" % where, c)
        w("stock/%s/items.json" % where, i)
        w("hours/%s/shifts.txt" % where, hours(seed + 10, n))
    w("stock/task.md", STOCK_TASK + "\n")
    w("hours/task.md", HOURS_TASK + "\n")
    w("stock/solution/build_stock.py", STOCK_SOL)
    w("hours/solution/weekly_hours.py", HOURS_SOL)
    w("stock/check.py", CHECK % ("build_stock.py", ["stock.json", "rejects.csv"]))
    w("hours/check.py", CHECK % ("weekly_hours.py", ["weekly.json", "problems.txt"]))
