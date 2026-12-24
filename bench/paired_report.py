"""Paired with/without report for runs made through the router on one model. Standard library only.

usage: python bench/paired_report.py RESULTS.jsonl FREEZE.json BASE_ARM TEST_ARM [--out FILE.md]

USD is MODELED: list price (from the freeze file) x provider-reported tokens, split into fresh input, cache reads, cache
writes (Anthropic only) and output. Pairs are (task, block). Every run counts, failed and capped runs included.
"""
import argparse, json, pathlib, random, statistics


def split(r, p):
    u = r["usage"] or {}
    inp, cached, out = u.get("input", 0), u.get("cached", 0), u.get("output", 0)
    w = r.get("cache_write") or 0
    c = {"fresh": (inp - cached - w) * p["in"], "read": cached * p["cached"], "write": w * p.get("cache_write", p["in"]),
         "out": out * p["out"]}
    c = {k: v / 1e6 for k, v in c.items()}
    return dict(tokens=inp + out, usd=sum(c.values()), **c)


def boot(xs, n=4000, seed=7):
    rng = random.Random(seed)
    ms = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return statistics.fmean(xs), ms[int(0.025 * n)], ms[int(0.975 * n) - 1]


def report(rows, prices, base, test, title):
    L = [f"# {title}", "", "Tokens and success: MEASURED (provider usage; hidden deterministic check). USD: MODELED at list price.", "",
         "| arm | runs | success | tokens/run | fresh $ | cache-read $ | output $ | USD/run | USD per success |", "|---|---|---|---|---|---|---|---|---|"]
    for a in (base, test):
        xs = [r for r in rows if r["arm"] == a]
        if not xs:
            continue
        s = [split(r, prices) for r in xs]
        ok = sum(r["success"] for r in xs)
        m = lambda k: statistics.fmean(v[k] for v in s)  # noqa: E731
        L.append(f"| {a} | {len(xs)} | {ok}/{len(xs)} | {m('tokens'):,.0f} | {m('fresh'):.5f} | {m('read'):.5f} | {m('out'):.5f} | {m('usd'):.5f} | "
                 f"{(sum(v['usd'] for v in s) / ok) if ok else float('nan'):.5f} |")
    by = {(r["task"], r.get("block", r.get("run")), r["arm"]): r for r in rows}
    keys = sorted({(t, k) for (t, k, a) in by if a == base and (t, k, test) in by})
    if keys:
        ds = [(by[(t, k, test)]["success"] - by[(t, k, base)]["success"], split(by[(t, k, test)], prices)["usd"] - split(by[(t, k, base)], prices)["usd"],
               split(by[(t, k, test)], prices)["tokens"] - split(by[(t, k, base)], prices)["tokens"], split(by[(t, k, base)], prices)["usd"]) for t, k in keys]
        s, u, tk = boot([d[0] for d in ds]), boot([d[1] for d in ds]), boot([d[2] for d in ds])
        rel = statistics.fmean(d[1] for d in ds) / statistics.fmean(d[3] for d in ds)
        L += ["", f"Paired {test} minus {base} (same task and block), mean with bootstrap 95% CI:", "",
              "| pairs | d success | d tokens/run | d USD/run | d USD relative |", "|---|---|---|---|---|",
              f"| {len(ds)} | {s[0]:+.3f} [{s[1]:+.3f}, {s[2]:+.3f}] | {tk[0]:+,.0f} [{tk[1]:+,.0f}, {tk[2]:+,.0f}] | {u[0]:+.5f} [{u[1]:+.5f}, {u[2]:+.5f}] | {rel:+.0%} |"]
        tasks = sorted({t for t, _ in keys})
        L += ["", "| task | " + f"{base} success | {test} success | {base} USD/run | {test} USD/run |", "|---|---|---|---|---|"]
        for t in tasks:
            ks = [k for tt, k in keys if tt == t]
            f = lambda a, fn: [fn(by[(t, k, a)]) for k in ks]  # noqa: E731
            L.append(f"| {t} | {sum(f(base, lambda r: r['success']))}/{len(ks)} | {sum(f(test, lambda r: r['success']))}/{len(ks)} | "
                     f"{statistics.fmean(f(base, lambda r: split(r, prices)['usd'])):.5f} | {statistics.fmean(f(test, lambda r: split(r, prices)['usd'])):.5f} |")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results"); ap.add_argument("freeze"); ap.add_argument("base"); ap.add_argument("test")
    ap.add_argument("--title", default="Paired comparison"); ap.add_argument("--out")
    a = ap.parse_args()
    rows = [json.loads(l) for l in pathlib.Path(a.results).read_text(encoding="utf-8").splitlines() if l.strip()]
    prices = json.loads(pathlib.Path(a.freeze).read_text(encoding="utf-8"))["prices_usd_per_1m"]
    txt = report(rows, prices, a.base, a.test, a.title)
    if a.out:
        pathlib.Path(a.out).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
