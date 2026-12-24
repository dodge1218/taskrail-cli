"""Offline replay of every lanes run: no model, no OpenClaw, no network. Linux/macOS (the checks use POSIX file modes).

python3 harness/replay.py   (from examples/lanes)

For each run: rebuild the delivered workspace (fixture + finals/<run>/lanes), rerun hidden/check.py, compare every
per-vulnerability verdict with the one recorded in runs/<run>.json; then recompute results/summary.json from the
recorded telemetry and compare. Prints REPLAY OK or the differences.
"""
import json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import analyze  # noqa: E402

RUN_IDS = ["S6-N1", "S6-T1", "S6-N2", "S6-T2", "S6-M1", "S6-N3", "S6-T3", "S2-N1", "S2-T1"]
FIXTURE = os.path.join(ROOT, "fixture")


def verdicts(h, lanes):
    return {(l, v): (r["reported"], r["exploit_blocked"], r["poc_valid"], r["verified"])
            for l in lanes for v, r in h[l]["vulns"].items()}


def main():
    diffs = []
    for rid in RUN_IDS:
        rec = json.load(open(os.path.join(ROOT, "runs", f"{rid}.json")))
        lanes = rec["lanes"]
        with tempfile.TemporaryDirectory() as t:
            ws = os.path.join(t, "ws")
            os.makedirs(os.path.join(ws, "lanes"))
            for f in ("BRIEF.md", "accept.py"):
                shutil.copy(os.path.join(FIXTURE, f), ws)
            for l in lanes:
                shutil.copytree(os.path.join(ROOT, "finals", rid, "lanes", l), os.path.join(ws, "lanes", l))
            p = subprocess.run([sys.executable, os.path.join(ROOT, "hidden", "check.py"), ws, FIXTURE, *lanes],
                               capture_output=True, text=True, timeout=1800)
            h = json.loads(p.stdout.strip().splitlines()[-1])
        a, b = verdicts(rec["hidden"], lanes), verdicts(h, lanes)
        bad = {k: (a[k], b.get(k)) for k in a if a[k] != b.get(k)}
        print(rid, "verified recorded", sum(x[3] for x in a.values()), "replayed", sum(x[3] for x in b.values()),
              "OK" if not bad else f"DIFF {bad}")
        if bad:
            diffs.append(rid)
    recorded = json.load(open(os.path.join(ROOT, "results", "summary.json")))
    again = [analyze.summarize(json.load(open(os.path.join(ROOT, "runs", f"{r['run']}.json")))) for r in recorded]
    keys = ("tokens", "fresh", "cached", "output", "calls", "sessions", "verified", "tokens_per_verified", "api_equiv_usd")
    for r, s in zip(recorded, again):
        for k in keys:
            if r[k] != s[k]:
                diffs.append(f"{r['run']}.{k}: {r[k]} != {s[k]}")
    print("REPLAY OK" if not diffs else f"REPLAY DIFFERENCES: {diffs}")
    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
