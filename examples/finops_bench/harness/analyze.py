"""Turn runs/*.json into results/summary.json, results/calls.csv and six SVG figures. Standard library only.

usage: python analyze.py RUNS_DIR OUT_DIR
Per-call numbers are provider-reported (Codex rollout token_count). A call belongs to a run if its timestamp lies inside
the run's [t0-1, t1+1] window (runs are sequential, so windows do not overlap). API-equivalent cost uses the rates
OpenClaw 2026.12.16 applies to openai/gpt-6-luna in its own per-turn estimates (MODELED; not an official price list,
not cash): input $0.10, cached input $0.01, output $0.50 per 1M tokens. Actual cash expenditure: $0 (subscription).
"""
import csv, glob, json, os, re, statistics, sys

RATE = {"fresh": 0.10e-6, "cached": 0.01e-6, "output": 0.50e-6}
COLORS = {"A": "#d1495b", "B": "#edae49", "C": "#00798c", "D": "#30638e"}
NAMES = {"A": "A native defaults", "B": "B native optimized", "C": "C TaskRail bounded+verified", "D": "D TaskRail+per-turn ctx"}


def load(runs_dir):
    runs = [json.load(open(f)) for f in sorted(glob.glob(os.path.join(runs_dir, "*.json"))) if "pilot" not in f]
    for r in runs:
        # a rollout (Codex thread) belongs to this run only if it started inside the run window; this drops the tail of
        # the previous run's thread when runs follow each other within a second
        first = {}
        for c in r["calls"]:
            first[c["rollout"]] = min(first.get(c["rollout"], c["ts"]), c["ts"])
        r["calls"] = [c for c in r["calls"] if first[c["rollout"]] >= r["t0"] - 1 and c["ts"] <= r["t1"] + 1]
        for c in r["calls"]:
            c["fresh"] = (c["input_total"] or 0) - (c["cached"] or 0)
            c["cost"] = c["fresh"] * RATE["fresh"] + (c["cached"] or 0) * RATE["cached"] + (c["output"] or 0) * RATE["output"]
    return runs


CLAIM = re.compile(r"^(done|completed|fixed|implemented)|\b(completed|is present|verified)\b", re.I)


def claims(r):
    """(done_claims, false_done_claims): agent/worker turns whose reply claims success, and how many of those the
    independent check that ran right after that turn rejected."""
    n = bad = 0
    for i, t in enumerate(r["turns"]):
        txt = (t.get("text") or "").strip()
        if not CLAIM.search(txt) or re.match(r"(?i)(blocked|i couldn)", txt):
            continue
        n += 1
        role = t.get("role", "")
        if role.startswith("worker:"):
            tid, att = role.split(":")[1], int(role.split("attempt")[1])
            chk = next((k for k in r["checks"] if k.get("task") == tid and k.get("attempt") == att), None)
        else:
            chk = r["checks"][i] if i < len(r["checks"]) else None
        if chk and any(not v["pass"] for v in chk["result"].values()):
            bad += 1
    return n, bad


def summarize(r):
    c = r["calls"]
    dc, fdc = claims(r)
    roles = [t.get("role", "") for t in r["turns"]]
    sup_turns = [t for t in r["turns"] if "human" in t.get("role", "") or "attempt2" in t.get("role", "")]
    return {"run": r["run_id"], "arm": r["arm"], "verified_complete": r["verified_complete"], "wall_s": r["wall_s"],
            "turns": len(r["turns"]), "calls": len(c), "processed": sum(x["total"] or 0 for x in c),
            "fresh_input": sum(x["fresh"] for x in c), "cached_input": sum(x["cached"] or 0 for x in c),
            "cache_write": sum(x["cache_write"] or 0 for x in c), "cache_write_reported": all(x["cache_write_field_present"] for x in c),
            "output": sum(x["output"] or 0 for x in c), "reasoning": sum(x["reasoning"] or 0 for x in c),
            "max_call_input": max((x["input_total"] or 0) for x in c) if c else 0,
            "min_call_input": min((x["input_total"] or 0) for x in c) if c else 0,
            "api_equiv_usd": round(sum(x["cost"] for x in c), 6), "cash_usd": 0.0,
            "human_interventions": r["human_interventions"], "budget_stop": r["budget_stop"],
            "retries_or_feedback_turns": len(sup_turns), "recovery_tokens": sum((t.get("usage") or {}).get("total", 0) for t in sup_turns),
            "verify_runs": len(r["checks"]), "done_claims": dc, "false_done_claims": fdc, "verify_seconds": round(sum(k["seconds"] for k in r["checks"]), 2),
            "orchestrator_inference_calls": 0 if r["arm"] in "CD" else None, "roles": roles,
            "openclaw_turn_total": sum((t.get("usage") or {}).get("total", 0) for t in r["turns"]),
            "used_percent_start": c[0]["used_percent"] if c else None, "used_percent_end": c[-1]["used_percent"] if c else None}


def agg(rows):
    out = {}
    for arm in sorted({x["arm"] for x in rows}):
        rs = [x for x in rows if x["arm"] == arm]
        ok = [x for x in rs if x["verified_complete"]]
        tot = sum(x["processed"] for x in rs)
        def ms(k):
            v = [x[k] for x in rs]
            nd = 6 if k == "api_equiv_usd" else 1
            return {"mean": round(statistics.mean(v), nd), "sd": round(statistics.stdev(v), nd) if len(v) > 1 else None, "min": min(v), "max": max(v)}
        out[arm] = {"n": len(rs), "verified": len(ok), "processed": ms("processed"), "calls": ms("calls"), "wall_s": ms("wall_s"),
                    "fresh_input": ms("fresh_input"), "cached_input": ms("cached_input"), "output": ms("output"),
                    "api_equiv_usd": ms("api_equiv_usd"), "human_interventions_total": sum(x["human_interventions"] for x in rs),
                    "false_done_claims_total": sum(x["false_done_claims"] for x in rs), "done_claims_total": sum(x["done_claims"] for x in rs),
                    "processed_per_verified_workflow": round(tot / len(ok)) if ok else None,
                    "api_equiv_usd_per_verified_workflow": round(sum(x["api_equiv_usd"] for x in rs) / len(ok), 6) if ok else None,
                    "cash_usd_total": 0.0}
    return out


# ---------- tiny SVG helpers ----------
W, H, L, R, T, B = 760, 420, 80, 20, 50, 60


def svg(title, body, xlabel, ylabel, legend):
    leg = "".join(f'<rect x="{L + 10 + i * 185}" y="{H - 18}" width="12" height="12" fill="{c}"/>'
                  f'<text x="{L + 26 + i * 185}" y="{H - 8}" font-size="12">{n}</text>' for i, (n, c) in enumerate(legend))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">'
            f'<rect width="100%" height="100%" fill="white"/><text x="{L}" y="28" font-size="16" font-weight="bold">{title}</text>'
            f'{body}<text x="{(L + W - R) / 2}" y="{H - 30}" font-size="12" text-anchor="middle">{xlabel}</text>'
            f'<text transform="translate(16,{(T + H - B) / 2}) rotate(-90)" font-size="12" text-anchor="middle">{ylabel}</text>{leg}</svg>')


def axes(xmax, ymax, nfmt=lambda v: f"{v:,.0f}"):
    sx = lambda x: L + (W - L - R) * x / (xmax or 1)
    sy = lambda y: H - B - (H - B - T) * y / (ymax or 1)
    g = f'<line x1="{L}" y1="{H - B}" x2="{W - R}" y2="{H - B}" stroke="#333"/><line x1="{L}" y1="{T}" x2="{L}" y2="{H - B}" stroke="#333"/>'
    for i in range(6):
        y = ymax * i / 5
        g += f'<line x1="{L}" y1="{sy(y)}" x2="{W - R}" y2="{sy(y)}" stroke="#eee"/><text x="{L - 6}" y="{sy(y) + 4}" font-size="11" text-anchor="end">{nfmt(y)}</text>'
        x = xmax * i / 5
        g += f'<text x="{sx(x)}" y="{H - B + 16}" font-size="11" text-anchor="middle">{nfmt(x) if xmax > 5 else round(x, 1)}</text>'
    return sx, sy, g


def lines(series, xmax, ymax, nfmt=lambda v: f"{v:,.0f}", marks=()):
    sx, sy, g = axes(xmax, ymax, nfmt)
    for pts, color, dash in series:
        if pts:
            g += f'<polyline fill="none" stroke="{color}" stroke-width="2" {dash} points="' + " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in pts) + '"/>'
    for x, y, color in marks:
        g += f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="5" fill="{color}" stroke="black"/>'
    return g


def bars(groups, ymax, nfmt=lambda v: f"{v:,.0f}", labels=None):
    """groups: [(label, [(value, color, seg_label)...stacked])]"""
    _, sy, g = axes(1, ymax, nfmt)
    g = g.split("<text")[0] + "".join(f'<line x1="{L}" y1="{sy(ymax * i / 5)}" x2="{W - R}" y2="{sy(ymax * i / 5)}" stroke="#eee"/>'
                                      f'<text x="{L - 6}" y="{sy(ymax * i / 5) + 4}" font-size="11" text-anchor="end">{nfmt(ymax * i / 5)}</text>' for i in range(6))
    bw = (W - L - R) / max(1, len(groups))
    for i, (lab, segs) in enumerate(groups):
        x, base = L + i * bw + bw * 0.2, 0
        for v, color, _ in segs:
            g += f'<rect x="{x:.1f}" y="{sy(base + v):.1f}" width="{bw * 0.6:.1f}" height="{sy(base) - sy(base + v):.1f}" fill="{color}"/>'
            base += v
        g += f'<text x="{x + bw * 0.3:.1f}" y="{sy(base) - 6:.1f}" font-size="11" text-anchor="middle">{nfmt(base)}</text>'
        g += f'<text x="{x + bw * 0.3:.1f}" y="{H - B + 16}" font-size="11" text-anchor="middle">{lab}</text>'
    return g


def figures(runs, rows, A, out):
    arms = sorted(A)
    leg = [(NAMES[a], COLORS[a]) for a in arms]
    dash = lambda k: 'stroke-dasharray="5,3"' if k % 3 == 1 else ('stroke-dasharray="2,2"' if k % 3 == 2 else "")
    rep = {}
    ser1, ser2, ser3, mk2, mk3 = [], [], [], [], []
    for r in runs:
        k = rep.setdefault(r["arm"], [])
        k.append(r)
        idx = len(k) - 1
        c = r["calls"]
        ser1.append(([(i + 1, x["input_total"]) for i, x in enumerate(c)], COLORS[r["arm"]], dash(idx)))
        cum, cc, p2, p3 = 0, 0.0, [(0, 0)], [(0, 0)]
        for x in c:
            cum += x["total"] or 0
            cc += x["cost"]
            p2.append((x["ts"] - r["t0"], cum))
            p3.append((x["ts"] - r["t0"], cc))
        ser2.append((p2, COLORS[r["arm"]], dash(idx)))
        ser3.append((p3, COLORS[r["arm"]], dash(idx)))
        if r["verified_complete"]:
            mk2.append((r["wall_s"], cum, COLORS[r["arm"]]))
            mk3.append((r["wall_s"], cc, COLORS[r["arm"]]))
    mxc = max(len(r["calls"]) for r in runs)
    mxi = max(x["input_total"] for r in runs for x in r["calls"])
    open(f"{out}/fig1_context_per_call.svg", "w").write(svg("1. Input context per inference call (provider-reported)", lines(ser1, mxc, mxi * 1.1),
        "inference call # within the workflow (all workers, in time order)", "input tokens (fresh + cached)", leg))
    mxt = max(r["wall_s"] for r in runs)
    mxp = max(p[-1][1] for p, _, _ in ser2)
    open(f"{out}/fig2_cumulative_tokens.svg", "w").write(svg("2. Cumulative processed tokens, whole workflow (dot = verified done)",
        lines(ser2, mxt, mxp * 1.1, marks=mk2), "elapsed seconds", "processed tokens (input incl. cached + output)", leg))
    mxu = max(p[-1][1] for p, _, _ in ser3)
    open(f"{out}/fig3_cumulative_cost.svg", "w").write(svg("3. Cumulative API-equivalent cost (MODELED; cash spent = $0)",
        lines(ser3, mxt, mxu * 1.1, nfmt=lambda v: f"${v:.4f}" if v < 1 else f"{v:,.0f}", marks=mk3), "elapsed seconds", "USD at OpenClaw catalog rates", leg))
    g4 = [(a, [(1e6 / A[a]["processed_per_verified_workflow"] if A[a]["processed_per_verified_workflow"] else 0, COLORS[a], "")]) for a in arms]
    open(f"{out}/fig4_verified_per_resource.svg", "w").write(svg("4. Verified workflows per 1M processed tokens (higher is better)",
        bars(g4, max(v for _, s in g4 for v, _, _ in s) * 1.2, nfmt=lambda v: f"{v:.1f}"), "arm", "verified workflows / 1M tokens", leg))
    g5 = []
    for a in arms:
        rs = [x for x in rows if x["arm"] == a]
        n = len(rs)
        rec = sum(x["recovery_tokens"] for x in rs) / n
        tot = sum(x["processed"] for x in rs) / n
        fr, ca, ou = (sum(x[k] for x in rs) / n for k in ("fresh_input", "cached_input", "output"))
        first = tot - rec
        g5.append((a, [(fr * first / tot, "#c0392b", "fresh input"), (ca * first / tot, "#7fb3d5", "cached input"),
                       (ou * first / tot, "#27ae60", "output"), (rec, "#8e44ad", "recovery / human-feedback turns")]))
    leg5 = [("fresh input", "#c0392b"), ("cached input", "#7fb3d5"), ("output", "#27ae60"), ("recovery+feedback", "#8e44ad")]
    open(f"{out}/fig5_resource_breakdown.svg", "w").write(svg("5. Mean tokens per workflow by kind (orchestrator inference: 0 in C)",
        bars(g5, max(sum(v for v, _, _ in s) for _, s in g5) * 1.2), "arm", "tokens per run (mean)", leg5))
    g6 = [(a, [(A[a]["human_interventions_total"], COLORS[a], "")]) for a in arms]
    open(f"{out}/fig6_human_interventions.svg", "w").write(svg(f"6. Human interventions needed (total over {min(A[a]['n'] for a in arms)}+ runs per arm)",
        bars(g6, max(1, max(v for _, s in g6 for v, _, _ in s)) * 1.3, nfmt=lambda v: f"{v:.0f}"), "arm", "times the human had to report failures", leg))


def main(runs_dir, out):
    os.makedirs(out, exist_ok=True)
    runs = load(runs_dir)
    rows = [summarize(r) for r in runs]
    A = agg(rows)
    json.dump({"rates_usd_per_token": RATE, "runs": rows, "arms": A}, open(f"{out}/summary.json", "w"), indent=1)
    with open(f"{out}/calls.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["run", "arm", "t_rel_s", "input_total", "cached", "fresh", "cache_write", "cache_write_field_present", "output", "reasoning", "total", "api_equiv_usd", "weekly_used_percent"])
        for r in runs:
            for x in r["calls"]:
                w.writerow([r["run_id"], r["arm"], round(x["ts"] - r["t0"], 1), x["input_total"], x["cached"], x["fresh"], x["cache_write"],
                            x["cache_write_field_present"], x["output"], x["reasoning"], x["total"], round(x["cost"], 8), x["used_percent"]])
    figures(runs, rows, A, out)
    for x in rows:
        if x["processed"] != x["openclaw_turn_total"]:
            print("WARNING provider-reported total differs from OpenClaw turn total:", x["run"], x["processed"], x["openclaw_turn_total"])
    for a, v in A.items():
        print(a, json.dumps(v))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
