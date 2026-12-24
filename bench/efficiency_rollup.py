"""Cache-adjusted rollup of the existing with/without-TaskRail measurements. No inference; frozen results are only read.

For every run the provider-reported usage is split into fresh input, cache reads, cache writes and output, and priced at the
list prices frozen with each experiment (MODELED from MEASURED tokens). Comparisons are paired on (task, block): same model,
tools, task and hidden deterministic check in both arms. Worker-only and complete-workflow cost are reported separately: in
experiments 2-3 the long and bounded arms have no non-worker calls (the bounded coordinator is code), so the two coincide; in
experiment 4 the reviewer calls are the difference.

usage: python bench/efficiency_rollup.py [--out FILE.md]
"""
import argparse, json, pathlib, random, statistics

HERE = pathlib.Path(__file__).resolve().parent
RES = HERE / "results"
P = {"in": 0.1, "cached": 0.01, "cache_write": 0.125, "out": 0.5}  # claude-haiku-5-5, as frozen in every freeze.json used here


def rows(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def split(r):
    u = r["usage"]
    w = r.get("cache_write") or 0
    fresh = u["input"] - u["cached"] - w
    c = dict(fresh=fresh * P["in"], read=u["cached"] * P["cached"], write=w * P["cache_write"], out=u["output"] * P["out"])
    c = {k: v / 1e6 for k, v in c.items()}
    base = sum(c.values())
    tier = (r.get("analysis") or {}).get("usd_tier_adjusted") or base
    return dict(tokens=u["total"], base=base, tier=tier, **c)


def boot(xs, n=4000, seed=7):
    if not xs:
        return (float("nan"),) * 3
    rng = random.Random(seed)
    ms = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return statistics.fmean(xs), ms[int(0.025 * n)], ms[int(0.975 * n) - 1]


def arm_table(rs, arms, label):
    out = [f"### {label}", "", "| arm | runs | success | tokens/run | fresh $ | cache-read $ | cache-write $ | output $ | USD/run (list) | USD/run (long-prompt tier) | USD per success (list) |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for a in arms:
        xs = [r for r in rs if r["arm"] == a]
        if not xs:
            continue
        s = [split(r) for r in xs]
        n, ok = len(xs), sum(r["success"] for r in xs)
        m = lambda k: statistics.fmean(v[k] for v in s)  # noqa: E731
        out.append(f"| {a} | {n} | {ok}/{n} | {m('tokens'):,.0f} | {m('fresh'):.4f} | {m('read'):.4f} | {m('write'):.4f} | {m('out'):.4f} | {m('base'):.4f} | {m('tier'):.4f} | "
                   f"{(sum(v['base'] for v in s) / ok if ok else float('nan')):.4f} |")
    return out


def paired(rs, a, b):
    by = {(r["task"], r.get("block", r.get("run")), r["arm"]): r for r in rs}
    keys = sorted({(t, k) for (t, k, arm) in by if arm == a and (t, k, b) in by})
    ds = [(by[(t, k, b)]["success"] - by[(t, k, a)]["success"], split(by[(t, k, b)])["base"] - split(by[(t, k, a)])["base"],
           split(by[(t, k, b)])["tokens"] - split(by[(t, k, a)])["tokens"], split(by[(t, k, a)])["base"]) for t, k in keys]
    return ds


def fmt_pair(label, ds):
    if not ds:
        return f"| {label} | 0 | | | | |"
    s, u, tk = boot([d[0] for d in ds]), boot([d[1] for d in ds]), boot([d[2] for d in ds])
    rel = statistics.fmean(d[1] for d in ds) / statistics.fmean(d[3] for d in ds)
    return (f"| {label} | {len(ds)} | {s[0]:+.3f} [{s[1]:+.3f}, {s[2]:+.3f}] | {tk[0]:+,.0f} [{tk[1]:+,.0f}, {tk[2]:+,.0f}] | "
            f"{u[0]:+.4f} [{u[1]:+.4f}, {u[2]:+.4f}] | {rel:+.0%} |")


def exp4_review(rs):
    """Experiment 4: worker-only vs complete-workflow USD from each run's per-call log (reviewer calls carry a rev.* tag)."""
    out = ["### Experiment 4: worker-only vs complete workflow (AI review vs deterministic event check)", "",
           "| arm | runs | success | worker USD/run | review USD/run | workflow USD/run | review share | workflow USD per success |", "|---|---|---|---|---|---|---|---|"]
    for a in ["A_none", "B_self", "C_continuous", "D_periodic", "E_event", "F_adaptive"]:
        xs = [r for r in rs if r["arm"] == a]
        wk = rv = 0.0
        for r in xs:
            st = RES / "2026-12-21-exp4" / "runs" / f"{r['task']}__{a}__{r.get('block', r['run'])}" / "stats.json"
            calls = json.loads(st.read_text(encoding="utf-8")).get("calls", []) if st.exists() else []
            for c in calls:
                if str(c.get("tag", "")).startswith("rev"):
                    rv += c.get("usd") or 0
                else:
                    wk += c.get("usd") or 0
        n, ok = len(xs), sum(r["success"] for r in xs)
        out.append(f"| {a} | {n} | {ok}/{n} | {wk / n:.4f} | {rv / n:.4f} | {(wk + rv) / n:.4f} | {rv / (wk + rv) if wk + rv else 0:.0%} | {(wk + rv) / ok:.4f} |")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    a = ap.parse_args()
    e2 = rows(RES / "2026-12-19-exp2" / "results.jsonl")
    e3 = rows(RES / "2026-12-19-exp3" / "results_main.jsonl")
    df = rows(RES / "2026-12-19-exp3" / "results_duefix.jsonl")
    e4 = rows(RES / "2026-12-21-exp4" / "results.jsonl")
    L = ["# Efficiency rollup: existing with/without measurements, cache-adjusted", "",
         "Generated by `bench/efficiency_rollup.py` from frozen results (read only). Tokens and success: MEASURED. USD: MODELED (list price x",
         "provider-reported tokens, split by fresh input, cache read, cache write and output; Haiku 5.5 prices frozen with each experiment).",
         "One model (claude-haiku-5-5), synthetic tasks, hidden deterministic checks. Small n: read the intervals.", "",
         "Worker-only = the worker's own calls. Complete workflow = every call in the run. In experiments 2-3 the long and bounded arms make",
         "no other calls (bounded coordination is code), so the two coincide. Development, construction and harness work are in neither.", ""]
    L += arm_table(e2, ["long", "compact", "bounded", "bounded_guarded"], "Experiment 2 (80k-token history, 6 tasks x 10 blocks)") + [""]
    L += arm_table(e3, ["long", "compact", "bounded", "incremental"], "Experiment 3 main (190k-token history, 6 tasks x 2 blocks)") + [""]
    L += arm_table(df, ["long", "compact", "bounded", "incremental"], "Experiment 3 due_dates with corrected specification (8 blocks)") + [""]
    L += ["### Paired: bounded (TaskRail) minus long (history in context), same task and block", "",
          "| comparison | pairs | d success (95% CI) | d tokens/run (95% CI) | d USD/run, list (95% CI) | d USD relative to long |", "|---|---|---|---|---|---|"]
    e2_ok = [r for r in e2 if r["task"] != "due_dates"]
    pooled = paired(e2_ok, "long", "bounded") + paired(e3, "long", "bounded") + paired(df, "long", "bounded")
    L += [fmt_pair("exp2, all 6 tasks", paired(e2, "long", "bounded")),
          fmt_pair("exp2, 5 tasks (due_dates spec defect excluded)", paired(e2_ok, "long", "bounded")),
          fmt_pair("exp3 main", paired(e3, "long", "bounded")),
          fmt_pair("exp3 due_dates corrected", paired(df, "long", "bounded")),
          fmt_pair("pooled (exp2 5 tasks + exp3 main + due_dates corrected)", pooled), ""]
    L += exp4_review(e4) + [""]
    txt = "\n".join(L) + "\n"
    if a.out:
        pathlib.Path(a.out).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
