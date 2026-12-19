import json
import pathlib

from .slots import overlaps

WEEK_CAP = 2400


def build(requests):
    out, week = [], {}
    for r in requests:
        if any(o["person"] == r["person"] and o["day"] == r["day"] and overlaps((o["start"], o["end"]), (r["start"], r["end"])) for o in out):
            continue
        mins = r["end"] - r["start"]
        if week.get(r["person"], 0) + mins > WEEK_CAP:
            continue
        week[r["person"]] = week.get(r["person"], 0) + mins
        out.append(dict(r))
    return out


def main():
    root = pathlib.Path(__file__).resolve().parent.parent
    reqs = json.loads((root / "config" / "requests.json").read_text(encoding="utf-8"))
    out = root / "out"
    out.mkdir(exist_ok=True)
    (out / "roster.json").write_text(json.dumps(build(reqs), indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
