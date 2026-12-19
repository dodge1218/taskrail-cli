#!/usr/bin/env python3
"""Frozen analysis for bench/pilot/PREREG.md. Usage: python bench/pilot_report.py RESULTS_DIR > report.md
Per arm: successes with Wilson 95% interval, sums/medians, USD and tokens per verified success. Paired view: guarded-type arm minus
native per (task, block) where BOTH succeeded. No significance test; descriptive only."""
import json, math, pathlib, statistics, sys
from collections import defaultdict

def wilson(k, n, z=1.96):
    if not n:
        return (0, 0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0, c - h), min(1, c + h))

def main(d):
    d = pathlib.Path(d)
    rows = [json.loads(l) for l in (d / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    fr = json.loads((d / "freeze.json").read_text(encoding="utf-8"))
    arms = fr["arms"]
    L = ["# Pilot report (instrumentation validation, NOT an efficacy claim)", "",
         f"commit {fr['commit'][:10]} | model {fr['model']} | runs {len(rows)} | blocks {1 + max(r['block'] for r in rows)} | cap ${fr['cap_usd']}", ""]
    L += ["| arm | runs | success (95% Wilson) | calls | total tokens | cache-read | cache-write | USD | USD per success | tokens per success | median latency s | plans | halted | bypassed requests |", "|" + "---|" * 14]
    for a in arms:
        r = [x for x in rows if x["arm"] == a]
        k = sum(x["success"] for x in r)
        lo, hi = wilson(k, len(r))
        u = lambda f: sum((x["usage"] or {}).get(f, 0) for x in r)
        usd = sum(x["usd_ledger"] or 0 for x in r)
        tok = u("total")
        g = lambda f: sum(x["guard"][f] for x in r)
        L.append(f"| {a} | {len(r)} | {k}/{len(r)} ({lo:.2f}-{hi:.2f}) | {sum(x['calls'] or 0 for x in r)} | {tok:,} | {u('cached'):,} | {sum(x['cache_write'] or 0 for x in r):,} | "
                 f"{usd:.4f} | {usd / k:.5f} | {tok / k:,.0f} | {statistics.median(x['latency_s'] for x in r):.2f} | {g('plans')} | {g('plans_halted')} | {g('bypassed_model_requests')} |"
                 if k else f"| {a} | {len(r)} | 0/{len(r)} | | | | | {usd:.4f} | n/a | n/a | | | | |")
    L += ["", "## Paired differences vs native (blocks where both succeeded; per-run mean of arm minus native)", "",
          "| arm | pairs | calls | total tokens | USD | latency s |", "|---|---|---|---|---|---|"]
    key = defaultdict(dict)
    for x in rows:
        key[(x["task"], x["block"])][x["arm"]] = x
    for a in arms[1:]:
        ps = [(v[a], v["native"]) for v in key.values() if a in v and "native" in v and v[a]["success"] and v["native"]["success"]]
        if not ps:
            continue
        m = lambda f: statistics.mean(f(x) - f(y) for x, y in ps)
        L.append(f"| {a} | {len(ps)} | {m(lambda r: r['calls'] or 0):+.2f} | {m(lambda r: (r['usage'] or {}).get('total', 0)):+,.0f} | {m(lambda r: r['usd_ledger'] or 0):+.5f} | {m(lambda r: r['latency_s']):+.2f} |")
    L += ["", "## Per task (successes / runs; mean calls)", "", "| task | " + " | ".join(arms) + " |", "|" + "---|" * (len(arms) + 1)]
    for t in sorted({r["task"] for r in rows}):
        cells = []
        for a in arms:
            r = [x for x in rows if x["task"] == t and x["arm"] == a]
            cells.append(f"{sum(x['success'] for x in r)}/{len(r)}; {statistics.mean(x['calls'] or 0 for x in r):.1f} calls" if r else "-")
        L.append(f"| {t} | " + " | ".join(cells) + " |")
    fails = [x for x in rows if not x["success"]]
    L += ["", f"Failed runs: {len(fails)}" + ("".join(f"\n- {x['task']} / {x['arm']} / block {x['block']}: exit {x['agent_exit']}, timed_out {x['timed_out']}, {x['check_output'][:100]}" for x in fails)), ""]
    print("\n".join(L))

if __name__ == "__main__":
    main(sys.argv[1])
