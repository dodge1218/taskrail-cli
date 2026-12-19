#!/usr/bin/env python3
"""Frozen analysis for experiment 3.   python bench/exp3_report.py RESULTS_DIR main|duefix > report.md"""
import collections, json, math, pathlib, random, statistics, sys

ARMS = ["long", "compact", "bounded", "incremental"]
LABEL = {"long": "A long", "compact": "B compact", "bounded": "C bounded (exp2 design)", "incremental": "E incremental"}


def wilson(k, n, z=1.96):
    if not n:
        return (0, 0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0, c - h), min(1, c + h))


def boot(xs, n=4000, seed=1):
    if len(xs) < 2:
        return (None, None)
    rng = random.Random(seed)
    ms = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return ms[int(.025 * n)], ms[int(.975 * n)]


def tot(r):
    u = r["usage"] or {}
    return u.get("total", 0)


def main(d, which):
    rows = [json.loads(l) for l in (pathlib.Path(d) / f"results_{which}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["arm"]].append(r)
    L = [f"# Experiment 3 results ({len(rows)} runs)", "", "MEASURED. Provider-reported tokens; USD = ledger (list price x tokens). One model, six tasks, synthetic history: see bench/exp3/PREREG.md.", ""]
    L += ["| arm | runs | success (95% CI) | calls/run | median input tokens/call | max input/call | total tokens/run | cache read/run | cache write/run | output/run | USD/run | USD per success | median latency s |", "|" + "---|" * 13]
    S = {}
    for a in ARMS:
        r = by.get(a, [])
        if not r:
            continue
        k = sum(x["success"] for x in r)
        lo, hi = wilson(k, len(r))
        an = [x["analysis"] for x in r]
        meds = [x["median_in"] for x in an if x["median_in"]]
        usd = sum(x["usd_ledger"] or 0 for x in r)
        S[a] = dict(n=len(r), k=k, usd=usd)
        f = lambda key: statistics.fmean((x["usage"] or {}).get(key, 0) for x in r)
        L.append(f"| {LABEL[a]} | {len(r)} | {k}/{len(r)} ({lo:.0%}-{hi:.0%}) | {statistics.fmean(x['calls'] or 0 for x in r):.1f} | {statistics.median(meds):,.0f} | {max((x['max_in'] or 0) for x in an):,} | "
                 f"{statistics.fmean(map(tot, r)):,.0f} | {f('cached'):,.0f} | {statistics.fmean(x['cache_write'] or 0 for x in r):,.0f} | {f('output'):,.0f} | {usd / len(r):.4f} | "
                 f"{(usd / k) if k else float('nan'):.4f} | {statistics.median(x['latency_s'] for x in r):.0f} |")
    # paired vs A
    L += ["", "## Paired differences vs A (same task and block), mean with bootstrap 95% CI", "", "| arm | n pairs | d total tokens | d USD | d calls | d median input/call |", "|---|---|---|---|---|---|"]
    key = {(x["task"], x["block"]): x for x in by.get("long", [])}
    for a in ARMS[1:]:
        dt, du, dc, dm = [], [], [], []
        for x in by.get(a, []):
            b = key.get((x["task"], x["block"]))
            if b:
                dt.append(tot(x) - tot(b)); du.append((x["usd_ledger"] or 0) - (b["usd_ledger"] or 0)); dc.append((x["calls"] or 0) - (b["calls"] or 0))
                dm.append((x["analysis"]["median_in"] or 0) - (b["analysis"]["median_in"] or 0))
        if dt:
            g = lambda v, fm: f"{statistics.fmean(v):{fm}} [{boot(v)[0]:{fm}}, {boot(v)[1]:{fm}}]" if len(v) > 1 else "n/a"
            L.append(f"| {LABEL[a]} | {len(dt)} | {g(dt, ',.0f')} | {g(du, '.4f')} | {g(dc, '.1f')} | {g(dm, ',.0f')} |")
    L += ["", "## Paired differences vs B compact", "", "| arm | n pairs | d total tokens | d USD | d calls |", "|---|---|---|---|---|"]
    kb = {(x["task"], x["block"]): x for x in by.get("compact", [])}
    for a in ("bounded", "incremental"):
        dt, du, dc = [], [], []
        for x in by.get(a, []):
            b = kb.get((x["task"], x["block"]))
            if b:
                dt.append(tot(x) - tot(b)); du.append((x["usd_ledger"] or 0) - (b["usd_ledger"] or 0)); dc.append((x["calls"] or 0) - (b["calls"] or 0))
        if len(dt) > 1:
            g = lambda v, fm: f"{statistics.fmean(v):{fm}} [{boot(v)[0]:{fm}}, {boot(v)[1]:{fm}}]"
            L.append(f"| {LABEL[a]} | {len(dt)} | {g(dt, ',.0f')} | {g(du, '.4f')} | {g(dc, '.1f')} |")
    if "incremental" in S and "long" in S and "compact" in S:
        e = by["incremental"]; A_ = by["long"]; B_ = by["compact"]
        m = lambda rs, f: statistics.fmean(f(x) for x in rs)
        red = lambda x, y: 1 - m(x, tot) / m(y, tot)
        cr = lambda x, y: 1 - m(x, lambda r: r["usd_ledger"] or 0) / m(y, lambda r: r["usd_ledger"] or 0)
        L += ["", "## Research targets (hypotheses; n is small)", "",
              f"- T1 total tokens: E vs A {red(e, A_):+.1%} reduction, E vs B {red(e, B_):+.1%} (target >= 90%)",
              f"- T2 actual USD: E vs A {cr(e, A_):+.1%}, E vs B {cr(e, B_):+.1%} (target >= 50%)",
              f"- T3 success: E {sum(x['success'] for x in e)}/{len(e)}, A {sum(x['success'] for x in A_)}/{len(A_)}, B {sum(x['success'] for x in B_)}/{len(B_)}",
              f"- T4 calls: E {m(e, lambda r: r['calls'] or 0):.1f}/run vs experiment-2 bounded arm 23.1/run (reference C here: {m(by['bounded'], lambda r: r['calls'] or 0):.1f}; long {m(A_, lambda r: r['calls'] or 0):.1f}; compact {m(B_, lambda r: r['calls'] or 0):.1f})"]
    # per task success
    tasks = sorted({r["task"] for r in rows})
    L += ["", "## Success by task (successes/runs)", "", "| task | " + " | ".join(LABEL[a] for a in ARMS if a in by) + " |", "|---|" + "---|" * len([a for a in ARMS if a in by])]
    for t in tasks:
        L.append(f"| {t} | " + " | ".join(f"{sum(x['success'] for x in by[a] if x['task'] == t)}/{sum(1 for x in by[a] if x['task'] == t)}" for a in ARMS if a in by) + " |")
    # omission
    L += ["", "## Violations by historical constraint (count of runs)", "", "| fact | " + " | ".join(LABEL[a] for a in ARMS if a in by) + " |", "|---|" + "---|" * len([a for a in ARMS if a in by])]
    facts = sorted({v for r in rows for v in r["analysis"]["violations"]})
    for f_ in facts:
        L.append(f"| {f_} | " + " | ".join(str(sum(f_ in x["analysis"]["violations"] for x in by[a])) for a in ARMS if a in by) + " |")
    L += ["", "## Context omission failures", "", "Failed runs whose violated constraint is a required fact of the task. 'retrieval omission' = the fact's source document was never in context (bounded: never shown or fetched; compact: summary dropped it); 'use failure' = it was in context and the rule was still violated.", "",
          "| arm | failed runs | omission: source not in context | use failure: in context, violated | other (no tagged violation) |", "|---|---|---|---|---|"]
    for a in ARMS:
        if a not in by:
            continue
        fl = [x for x in by[a] if not x["success"]]
        om = us = ot = 0
        for x in fl:
            v = [i for i in x["analysis"]["violations"] if i.startswith("F")]
            if not v:
                ot += 1; continue
            ctx = x["analysis"]["facts_in_context"] or {}
            if any(ctx.get(i) in ("never_shown", "initial_then_compacted") for i in v):
                om += 1
            else:
                us += 1
        L.append(f"| {LABEL[a]} | {len(fl)} | {om} | {us} | {ot} |")
    L += ["", "## Orchestration accounting (mean per run)", "", "| arm | nodes | groups | retrieval ops (recall) | escalations | compactions | rebuilds | forced advances |", "|---|---|---|---|---|---|---|---|"]
    for a in ARMS:
        if a in by:
            an = [x["analysis"] for x in by[a]]
            m = lambda k: statistics.fmean(x[k] for x in an)
            L.append(f"| {LABEL[a]} | {m('nodes'):.1f} | {m('groups'):.1f} | {m('recalls'):.1f} | {m('escalations'):.2f} | {m('compactions'):.2f} | {m('rebuilds'):.2f} | {m('forced_advances'):.2f} |")
    print("\n".join(L))


main(sys.argv[1], sys.argv[2])
