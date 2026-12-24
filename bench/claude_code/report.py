"""python report_cc.py rows.jsonl spend.jsonl : table per arm and paired differences, no model."""
import collections, json, random, statistics as st, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
calls = collections.defaultdict(list)
for l in open(sys.argv[2]):
    r = json.loads(l)
    calls[r["tag"]].append(r)
HELD = {"slug", "release", "stack", "hours", "latefee"}
def summ(x):
    c = calls[x["run"]]; u = [r["usage"] or {} for r in c]; g = lambda k: sum(v.get(k) or 0 for v in u)
    x.update(calls=len(c), fresh=g("fresh"), cached=g("cached"), write=g("cache_write"), out=g("output"), usd=sum(r["usd"] for r in c), unknown=sum(1 for r in c if not r["usage"]),
             chat_usd=sum(r["usd"] for r in c if "sonnet" in r["model"])); x["tokens"] = x["fresh"] + x["cached"] + x["write"] + x["out"]
    first = min(c, key=lambda r: r["t"])["usage"] or {} if c else {}
    m = min(c, key=lambda r: r["t"])["model"] if c else ""; p = (2, .10, 2.5) if "sonnet" in m else (.10, .01, .125)
    x["cold_usd"] = x["usd"] + (first.get("cached") or 0) * (p[2] - p[1]) / 1e6   # the first call's cache reads came from an earlier run
for x in rows: summ(x)
def boot(v, n=4000):
    """v: (task, difference). Whole tasks are drawn, so that repetitions of one task do not count as independent."""
    g = collections.defaultdict(list); [g[t].append(d) for t, d in v]; g = list(g.values()); r = random.Random(1)
    m = sorted(st.fmean([d for c in r.choices(g, k=len(g)) for d in c]) for _ in range(n)); return m[int(.025 * n)], m[int(.975 * n)]
for title, sel in (("all", lambda t: True), ("held out", HELD.__contains__), ("tuning", lambda t: t not in HELD)):
    print(f"\n### {title}\n| arm | runs | hidden passed | calls | fresh | cache reads | cache writes | output | tokens | $ | $ cold start | $ per success (cold) | seconds, median | through TaskRail | faults |\n|" + "---|" * 15)
    for a in ("CN", "CT", "CH", "TR"):
        r = [x for x in rows if x["arm"] == a and sel(x["task"])]
        if not r: continue
        s = sum(bool(x["hidden_pass"]) for x in r); f = lambda k: sum(x[k] for x in r)
        print(f"| {a} | {len(r)} | {s} | {f('calls')} | {f('fresh'):,} | {f('cached'):,} | {f('write'):,} | {f('out'):,} | {f('tokens'):,} | {f('usd'):.4f} | {f('cold_usd'):.4f} | {f('cold_usd')/s if s else float('nan'):.4f} | {st.median(x['wall_s'] for x in r):.0f} | {sum(x['taskrail_calls']>0 for x in r)} | {sum(bool(x['infra_error']) for x in r)} |")
    by = {(x["arm"], x["task"], x["rep"]): x for x in rows if sel(x["task"])}
    for a, b in (("CT", "CN"), ("CT", "CH"), ("TR", "CN"), ("TR", "CH")):
        p = [(by[k], by[(b,) + k[1:]]) for k in by if k[0] == a and (b,) + k[1:] in by]
        if len(p) < 2: continue
        for k in ("usd", "cold_usd", "tokens", "wall_s"):
            d = [x[k] - y[k] for x, y in p]; lo, hi = boot([(x['task'], x[k] - y[k]) for x, y in p]); print(f"- {a} minus {b}, {k}, {len(p)} pairs: {st.fmean(d):,.4f} [{lo:,.4f}, {hi:,.4f}]; ratio of sums {sum(x[k] for x,_ in p)/sum(y[k] for _,y in p):.2f}")
print("\nPer task (hidden passed of runs, $ cold):")
for t in sorted({x["task"] for x in rows}):
    print(t, *(f"{a} {sum(bool(x['hidden_pass']) for x in rows if x['arm']==a and x['task']==t)}/{sum(x['arm']==a and x['task']==t for x in rows)} ${sum(x['cold_usd'] for x in rows if x['arm']==a and x['task']==t):.3f}" for a in ("CN","CT","CH","TR")), sep=" | ")
