import collections, json, pathlib, sys

root = pathlib.Path(__file__).resolve().parent.parent
roster = json.loads((root / "out" / "roster.json").read_text(encoding="utf-8"))
bad = []
by_day = collections.defaultdict(list)
week = collections.Counter()
for a in roster:
    week[a["person"]] += a["end"] - a["start"]
    for b in by_day[(a["person"], a["day"])]:
        if a["start"] < b["end"] and b["start"] < a["end"]:
            bad.append(f"{a['person']} has overlapping shifts on {a['day']}")
    by_day[(a["person"], a["day"])].append(a)
for p, m in week.items():
    if m > 2400:
        bad.append(f"{p} is rostered {m / 60:.1f}h, over the 40h weekly cap")
print("\n".join(bad) or "roster ok")
sys.exit(1 if bad else 0)
