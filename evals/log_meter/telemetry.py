"""Aggregate Claude Code / Codex CLI token telemetry over a UTC window. Aggregates only: no prompt text, no keys."""
import json, os, glob, statistics, collections, sys, datetime
import argparse, pathlib
ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("out", help="output JSON path")
ap.add_argument("--start", required=True, help="UTC window start, YYYY-MM-DDTHH:MM")
ap.add_argument("--end", required=True, help="UTC window end, YYYY-MM-DDTHH:MM")
ap.add_argument("--home", default=str(pathlib.Path.home()), help="dir holding .claude/ and .codex/")
ap.add_argument("--ledger", help="optional TaskRail router spend ledger (JSONL)")
ap.add_argument("--spawns", help="optional Claude spawn log (JSONL)")
A = ap.parse_args()

LO, HI = A.start, A.end
HOME = A.home.replace("\\", "/")
T0 = datetime.datetime.fromisoformat(LO).replace(tzinfo=datetime.timezone.utc).timestamp()
out = {}

def inwin(ts):
    return ts and LO <= ts[:16] < HI

# ---------- Claude Code ----------
claude = []
for f in glob.glob(HOME + "/.claude/projects/**/*.jsonl", recursive=True):
    if os.path.getmtime(f) < T0:  # file not written since window start
        continue
    seen = {}
    model = collections.Counter()
    tr = False
    try:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not tr and "taskrail" in line.lower():
                    tr = True
                if '"usage"' not in line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("type") != "assistant" or not inwin(e.get("timestamp")):
                    continue
                m = e.get("message", {})
                u = m.get("usage") or {}
                key = (m.get("id"), e.get("requestId"))
                seen[key] = (e["timestamp"], u)
                model[m.get("model")] += 1
    except Exception as ex:
        continue
    if not seen:
        continue
    reqs = sorted(seen.values())
    inp = sum(u.get("input_tokens", 0) for _, u in reqs)
    cw = sum(u.get("cache_creation_input_tokens", 0) for _, u in reqs)
    cr = sum(u.get("cache_read_input_tokens", 0) for _, u in reqs)
    o = sum(u.get("output_tokens", 0) for _, u in reqs)
    ctx = [u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0) for _, u in reqs]
    small_big = sum(1 for (_, u), c in zip(reqs, ctx) if u.get("output_tokens", 0) < 200 and c > 100_000)
    rel = os.path.relpath(f, HOME + "/.claude/projects").replace("\\", "/")
    claude.append(dict(
        file=rel, sub="/subagents/" in rel or "agent-" in os.path.basename(f),
        taskrail=tr, model=model.most_common(1)[0][0], reqs=len(reqs),
        inp=inp, cw=cw, cr=cr, out=o,
        ctx_first=ctx[0], ctx_med=int(statistics.median(ctx)), ctx_max=max(ctx), ctx_last=ctx[-1],
        reread=round(cr / max(ctx), 1) if max(ctx) else 0,
        small_out_big_ctx=small_big,
        t0=reqs[0][0][11:16], t1=reqs[-1][0][11:16],
        # 10-point context curve for plotting
        curve=[ctx[int(i * (len(ctx) - 1) / 9)] for i in range(10)] if len(ctx) >= 10 else ctx,
    ))
out["claude"] = sorted(claude, key=lambda r: -(r["cr"] + r["cw"]))

# ---------- Codex CLI ----------
codex = []
for f in glob.glob(HOME + "/.codex/sessions/**/*.jsonl", recursive=True) + glob.glob(HOME + "/.codex/archived_sessions/*.jsonl"):
    if os.path.getmtime(f) < T0:
        continue
    base_tot, last_tot, calls, model, tr, ctx = None, None, 0, None, False, []
    t0 = t1 = None
    with open(f, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not tr and "taskrail" in line.lower():
                tr = True
            if '"turn_context"' in line and model is None:
                try:
                    model = json.loads(line)["payload"].get("model")
                except Exception:
                    pass
            if '"token_count"' not in line:
                continue
            try:
                e = json.loads(line)
            except Exception:
                continue
            info = (e.get("payload") or {}).get("info") or {}
            if not info:
                continue
            ts = e.get("timestamp") or ""
            if ts[:16] < LO:  # resumed threads: remember the running total at window start
                base_tot = info.get("total_token_usage")
                continue
            if not inwin(ts):
                continue
            last_tot = info.get("total_token_usage")
            lu = info.get("last_token_usage") or {}
            ctx.append(lu.get("input_tokens", 0))
            calls += 1
            t0 = t0 or e["timestamp"][11:16]
            t1 = e["timestamp"][11:16]
    if not last_tot:
        continue
    b = base_tot or {}
    d = lambda k: last_tot.get(k, 0) - b.get(k, 0)  # usage inside the window only
    codex.append(dict(file=os.path.basename(f)[:40], resumed=bool(base_tot), model=model, taskrail=tr, calls=calls,
                      inp=d("input_tokens"), cached=d("cached_input_tokens"),
                      out=d("output_tokens"), ctx_first=ctx[0], ctx_max=max(ctx), ctx_last=ctx[-1], t0=t0, t1=t1))
out["codex"] = sorted(codex, key=lambda r: -r["inp"])

# ---------- OpenAI router ledger ----------
def effective_ledger_rows(path):
    if not path:
        return []
    with open(path, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    settled_ids = {r.get("id") for r in rows if r.get("kind") == "settle" and r.get("id")}
    return [r for r in rows if not (r.get("kind") == "reservation" and r.get("id") in settled_ids)]


agg = collections.defaultdict(lambda: dict(calls=0, inp=0, cached=0, out=0, usd=0.0, labels=set()))
for r in effective_ledger_rows(A.ledger):
    if not inwin(r.get("ts", "").replace("+00:00", "")):
        continue
    k = (r.get("account", "?"), r["model"])
    a = agg[k]
    a["calls"] += 1; a["inp"] += r.get("in", 0); a["cached"] += r.get("cached", 0) or 0
    a["out"] += r.get("out", 0); a["usd"] += r.get("usd", 0) or 0; a["labels"].add(r.get("label"))
out["openai"] = {f"{k[0]}|{k[1]}": {**v, "usd": round(v["usd"], 4), "labels": len(v["labels"])} for k, v in agg.items()}

# ---------- Claude spawn log ----------
sp = collections.Counter()
for line in (open(A.spawns, encoding="utf-8") if A.spawns else []):
    r = json.loads(line)
    if inwin(r.get("ts", "").replace("+00:00", "")):
        sp[(r.get("model"), r.get("effort"))] += 1
out["spawns"] = {f"{k[0]}|{k[1]}": v for k, v in sp.items()}

json.dump(out, open(A.out, "w"), indent=1, default=list)
print("claude sessions", len(claude), "codex", len(codex), "openai rows", sum(v["calls"] for v in agg.values()))
