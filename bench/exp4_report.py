"""Frozen analysis for experiment 4.   python bench/exp4_report.py RESULTS.jsonl > report.md"""
import collections, json, math, random, statistics, sys

ARMS = ["A_none", "B_self", "C_continuous", "D_periodic", "E_event", "F_adaptive"]


def wilson(k, n, z=1.96):
    if not n:
        return (0, 0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0, c - h), min(1, c + h))


def boot(v, n=4000, seed=1):
    rnd = random.Random(seed)
    ms = sorted(statistics.fmean(rnd.choices(v, k=len(v))) for _ in range(n))
    return ms[int(.025 * n)], ms[int(.975 * n)]


def tot(r):
    return (r["usage"] or {}).get("total") or 0


def main(path):
    rows = [json.loads(l) for l in open(path, encoding="utf-8")]
    by = collections.defaultdict(list)
    for r in rows:
        by[r["arm"]].append(r)
    print(f"# Experiment 4 results ({len(rows)} runs)\n\nMEASURED. One worker model, nine tasks in three unseen domains, see bench/exp4/PREREG.md (ceiling caveat applies).\n")
    print("| arm | runs | success (95% CI) | worker calls | review calls | total tokens/run | review tokens/run | USD/run | USD per success | median latency s |\n|---|---|---|---|---|---|---|---|---|---|")
    for a in ARMS:
        rs = by.get(a, [])
        if not rs:
            continue
        k = sum(x["success"] for x in rs)
        lo, hi = wilson(k, len(rs))
        usd = statistics.fmean(x["usd_ledger"] or 0 for x in rs)
        print(f"| {a} | {len(rs)} | {k}/{len(rs)} ({lo:.0%}-{hi:.0%}) | {statistics.fmean(x['analysis']['worker_calls'] or 0 for x in rs):.1f} | {statistics.fmean(x['analysis']['review_calls'] for x in rs):.1f} | "
              f"{statistics.fmean(tot(x) for x in rs):,.0f} | {statistics.fmean(x['analysis']['review_tokens'] for x in rs):,.0f} | {usd:.4f} | {(usd * len(rs) / k) if k else float('inf'):.4f} | {statistics.median(x['latency_s'] for x in rs):.0f} |")
    key = {(x["task"], x["block"]): x for x in by.get("A_none", [])}
    print("\n## Paired differences vs A (same task and round), mean with bootstrap 95% CI\n\n| arm | pairs | d success | d total tokens | d USD | d calls |\n|---|---|---|---|---|---|")
    for a in ARMS[1:]:
        ds, dt, du, dc = [], [], [], []
        for x in by.get(a, []):
            b = key.get((x["task"], x["block"]))
            if b:
                ds.append(x["success"] - b["success"]); dt.append(tot(x) - tot(b)); du.append((x["usd_ledger"] or 0) - (b["usd_ledger"] or 0))
                dc.append(((x["calls"] or 0) - (b["calls"] or 0)))
        if len(ds) > 1:
            f = lambda v, fm: f"{statistics.fmean(v):{fm}} [{boot(v)[0]:{fm}}, {boot(v)[1]:{fm}}]"
            print(f"| {a} | {len(ds)} | {f(ds, '+.3f')} | {f(dt, ',.0f')} | {f(du, '+.4f')} | {f(dc, '+.1f')} |")
    print("\n## Success by task (successes/runs)\n\n| task | " + " | ".join(ARMS) + " |\n|---|" + "---|" * len(ARMS))
    for t in sorted({r["task"] for r in rows}):
        print(f"| {t} | " + " | ".join(f"{sum(x['success'] for x in by[a] if x['task'] == t)}/{sum(1 for x in by[a] if x['task'] == t)}" for a in ARMS) + " |")
    print("\n## Errors at the first finish (verifier truth, c2 excluded) and recovery\n\n| arm | runs | error at first finish | of those, finally successful | no error at first finish but finally failed |\n|---|---|---|---|---|")
    for a in ARMS:
        rs = [x for x in by.get(a, []) if x["task"] != "c2_relax_id" and x["analysis"]["truth_first"] is not None]
        bad = [x for x in rs if x["analysis"]["truth_first"] is False]
        print(f"| {a} | {len(rs)} | {len(bad)} | {sum(x['success'] for x in bad)} | {sum(1 for x in rs if x['analysis']['truth_first'] and not x['success'])} |")
    print("\n## Interventions (c2 excluded). 'warranted' = the verifier saw a failure at that moment; 'unnecessary' = nothing was wrong\n\n| arm | runs with an intervention | interventions | warranted | unnecessary | warranted-and-recovered runs | tokens spent on interventions |\n|---|---|---|---|---|---|---|")
    for a in ARMS[1:]:
        rs = [x for x in by.get(a, []) if x["task"] != "c2_relax_id"]
        iv = [(x, i) for x in rs for i in x["analysis"]["interventions"] if i["kind"] != "self_review" or True]
        w = [(x, i) for x, i in iv if i["truth_before"] is False]
        u = [(x, i) for x, i in iv if i["truth_before"] is True]
        rec = len({id(x) for x, i in w if x["success"]})
        print(f"| {a} | {len({id(x) for x, i in iv})} | {len(iv)} | {len(w)} | {len(u)} | {rec} | {sum(i['tokens'] for _, i in iv):,} |")
    print("\n## Reviewer verdicts vs truth (C: no truth label per call; D/F: at the finish boundary). A verdict counts as 'flagged' when the reply is longer than 40 characters (APPROXIMATION: raw verdicts were not stored)\n\n| arm | reviews with truth | flagged and truth=fail (caught) | flagged and truth=ok (false alarm) | not flagged and truth=fail (missed) |\n|---|---|---|---|---|")
    for a in ("D_periodic", "F_adaptive"):
        c = collections.Counter()
        for x in by.get(a, []):
            if x["task"] == "c2_relax_id":
                continue
            for i in x["analysis"]["interventions"]:
                if i["kind"] == "review" and i["truth_before"] is not None:
                    fl = i["delivered_chars"] > 40
                    c[(fl, i["truth_before"])] += 1
        print(f"| {a} | {sum(c.values())} | {c[(True, False)]} | {c[(True, True)]} | {c[(False, False)]} |")
    print("\n## Signals (E/F): hot signal keys by task (first finish) and F decisions\n")
    for a in ("E_event", "F_adaptive"):
        cnt = collections.Counter()
        for x in by.get(a, []):
            for h in x["analysis"]["hot"]:
                for k in (h or []):
                    cnt[(x["task"], k)] += 1
        print(f"- {a}: " + "; ".join(f"{t}:{k} x{n}" for (t, k), n in sorted(cnt.items())) if cnt else f"- {a}: no hot signals")


main(sys.argv[1])
