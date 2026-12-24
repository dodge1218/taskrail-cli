import datetime, json, os, re

out, bad, seen = {}, [], set()
for n, line in enumerate(open("data/shifts.txt", encoding="utf-8").read().splitlines(), 1):
    if not line.strip() or line.startswith("#") or line in seen:
        continue
    seen.add(line)
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d) \| ([^|]+?) \| (\d\d):(\d\d)-(\d\d):(\d\d)(?: \| break (\d+))?\s*", line)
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
open("out/problems.txt", "w", encoding="utf-8").write("".join(b + "\n" for b in bad))
