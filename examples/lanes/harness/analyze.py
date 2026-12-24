"""Summarize lanes runs: python3 analyze.py RUN_ID [RUN_ID ...]  (reads runs/<id>.json, writes results/summary.json + figures).

Rates for API-equivalent cost are the ones used in the maintenance benchmark (MODELED, not an official price):
$0.10 / 1M fresh input, $0.01 / 1M cached input, $0.50 / 1M output. Cash cost of every run: $0 (subscription).
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RUNS, OUT = os.path.join(ROOT, "runs"), os.path.join(ROOT, "results")
RATE = {"fresh": 0.10, "cached": 0.01, "output": 0.50}


def summarize(rec):
    c = rec["calls"]
    roles = {}
    rp = os.path.join(RUNS, f"{rec['run_id']}.roles.json")
    if os.path.exists(rp):
        roles = json.load(open(rp))
    by_roll = {}
    for x in c:
        by_roll.setdefault(x["rollout"], []).append(x)
    sessions = []
    for r, xs in by_roll.items():
        sessions.append({"rollout": r, "role": roles.get(r, "worker" if xs[0].get("tag") else "orchestrator"),
                         "tag": xs[0].get("tag"), "calls": len(xs), "first_prompt": xs[0]["input_total"],
                         "max_prompt": max(x["input_total"] for x in xs), "tokens": sum(x["total"] for x in xs),
                         "prompt_series": [x["input_total"] for x in xs]})
    tot = sum(x["total"] for x in c)
    fresh = sum(x["input_total"] - x["cached"] for x in c)
    cached = sum(x["cached"] for x in c)
    out = sum(x["output"] for x in c)
    usd = fresh / 1e6 * RATE["fresh"] + cached / 1e6 * RATE["cached"] + out / 1e6 * RATE["output"]
    h = rec.get("hidden", {})
    lanes = rec["lanes"]
    ver = sum(h.get(l, {}).get("verified_deliverables", 0) for l in lanes)
    orch = [s for s in sessions if s["role"] == "orchestrator"]
    return {
        "run": rec["run_id"], "arm": rec["arm"], "lanes": len(lanes), "wall_s": rec["wall_s"],
        "tokens": tot, "fresh": fresh, "cached": cached, "output": out, "cache_share": round(cached / max(1, fresh + cached), 3),
        "cache_write_reported_zero": all(x["cache_write_field_present"] and x["cache_write"] == 0 for x in c),
        "calls": len(c), "sessions": len(sessions), "largest_prompt": max((x["input_total"] for x in c), default=0),
        "orchestrator_tokens": sum(s["tokens"] for s in orch), "orchestrator_calls": sum(s["calls"] for s in orch),
        "orchestrator_max_prompt": max((s["max_prompt"] for s in orch), default=0),
        "api_equiv_usd": round(usd, 6), "verified": ver, "planted": h.get("_total", {}).get("planted"),
        "lanes_complete": h.get("_total", {}).get("lanes_complete"), "integrity_ok": h.get("_total", {}).get("integrity_ok"),
        "decoys_reported": sum(len(h.get(l, {}).get("decoys_reported", [])) for l in lanes),
        "findings_reported": sum(h.get(l, {}).get("findings_reported", 0) for l in lanes),
        "remediated": sum(v.get("exploit_blocked", False) for l in lanes for v in h.get(l, {}).get("vulns", {}).values()),
        "reported_planted": sum(v.get("reported", False) for l in lanes for v in h.get(l, {}).get("vulns", {}).values()),
        "tokens_per_verified": round(tot / ver) if ver else None,
        "verified_per_Mtok": round(ver / (tot / 1e6), 2) if tot else None,
        "usd_per_verified": round(usd / ver, 6) if ver else None,
        "human_interventions": rec["human_interventions"], "external_stop": rec.get("external_stop"),
        "budget": rec.get("budget"), "delegation_mode": (rec.get("delegation_plan") or {}).get("mode"),
        "stopped_at_cap": sum(1 for t in rec["turns"] if t.get("stopped_at_cap")),
        "refused": sum(1 for r in rec.get("receipts", []) if r.get("event") == "refused"),
        "used_percent": [rec.get("used_percent_start"), rec.get("used_percent_end")],
        "per_lane": {l: {"verified": h.get(l, {}).get("verified_deliverables"), "complete": h.get(l, {}).get("lane_complete"),
                         "decoys": h.get(l, {}).get("decoys_reported"), "findings": h.get(l, {}).get("findings_reported")} for l in lanes},
        "sessions_detail": sessions,
    }


def bars(title, rows, key, fmt, path, unit=""):
    w, h, left, top, bh = 720, 60 + 34 * len(rows), 200, 40, 22
    mx = max((r[key] or 0) for r in rows) or 1
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="Segoe UI,Arial" font-size="13">',
         f'<rect width="{w}" height="{h}" fill="#fff"/><text x="16" y="24" font-size="15" font-weight="600">{title}</text>']
    for i, r in enumerate(rows):
        y = top + i * 34
        v = r[key] or 0
        bw = (w - left - 120) * v / mx
        col = {"T": "#2a6fdb", "N": "#8a8f98", "M": "#d08a2a"}[r["arm"]]
        s.append(f'<text x="16" y="{y + 16}">{r["label"]}</text><rect x="{left}" y="{y}" width="{bw:.1f}" height="{bh}" fill="{col}"/>'
                 f'<text x="{left + bw + 6:.1f}" y="{y + 16}">{fmt.format(v)}{unit}</text>')
    s.append("</svg>")
    open(path, "w").write("\n".join(s))


def growth(rows, path):
    w, h, l, b = 760, 360, 60, 40
    series = []
    for r in rows:
        for s in r["sessions_detail"]:
            series.append((r["arm"], s["prompt_series"]))
    mx_y = max((max(p) for _, p in series), default=1)
    mx_x = max((len(p) for _, p in series), default=1)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="Segoe UI,Arial" font-size="12">',
           f'<rect width="{w}" height="{h}" fill="#fff"/><text x="16" y="22" font-size="15" font-weight="600">'
           f'Prompt size per inference call, every session (grey: native, blue: TaskRail)</text>',
           f'<line x1="{l}" y1="{h - b}" x2="{w - 20}" y2="{h - b}" stroke="#999"/><line x1="{l}" y1="40" x2="{l}" y2="{h - b}" stroke="#999"/>',
           f'<text x="{l}" y="{h - 10}">call # within session (max {mx_x})</text><text x="4" y="52">{mx_y:,}</text><text x="40" y="{h - b}">0</text>']
    for arm, p in series:
        pts = " ".join(f"{l + (w - l - 30) * i / max(1, mx_x - 1):.1f},{h - b - (h - b - 50) * v / mx_y:.1f}" for i, v in enumerate(p))
        out.append(f'<polyline fill="none" stroke="{"#2a6fdb" if arm == "T" else "#8a8f98"}" stroke-width="1.5" opacity="0.8" points="{pts}"/>')
    out.append("</svg>")
    open(path, "w").write("\n".join(out))


def scatter(rows, path):
    w, h, l, b = 760, 420, 70, 50
    mx = max(r["tokens"] for r in rows) * 1.1
    my = 17
    col = {"T": "#2a6fdb", "N": "#8a8f98", "M": "#d08a2a"}
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" font-family="Segoe UI,Arial" font-size="12">',
           f'<rect width="{w}" height="{h}" fill="#fff"/><text x="16" y="22" font-size="15" font-weight="600">'
           'Verified deliverables vs whole-system tokens, every run (hidden check; 17 planted at 6 lanes, 5 at 2)</text>',
           f'<line x1="{l}" y1="{h - b}" x2="{w - 20}" y2="{h - b}" stroke="#999"/><line x1="{l}" y1="40" x2="{l}" y2="{h - b}" stroke="#999"/>',
           f'<text x="{(w) / 2 - 60}" y="{h - 12}">tokens (provider-reported, all sessions)</text>',
           f'<text x="8" y="50">17</text><text x="16" y="{h - b}">0</text>']
    for t in range(0, int(mx), 200000):
        x = l + (w - l - 30) * t / mx
        out.append(f'<text x="{x - 10:.0f}" y="{h - b + 16}">{t // 1000}k</text>')
    for k, (lab, c) in enumerate((("TaskRail", "T"), ("Native", "N"), ("Native + explicit subagents", "M"))):
        out.append(f'<circle cx="{w - 230}" cy="{60 + 18 * k}" r="6" fill="{col[c]}"/><text x="{w - 218}" y="{64 + 18 * k}">{lab}</text>')
    for r in rows:
        x = l + (w - l - 30) * r["tokens"] / mx
        y = h - b - (h - b - 50) * r["verified"] / my
        shape = "" if r["lanes"] == 6 else ' stroke="#000" stroke-width="1.5"'
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="{col[r["arm"]]}"{shape}/>'
                   f'<text x="{x + 9:.1f}" y="{y + 4:.1f}">{r["run"]}</text>')
    out.append(f'<text x="{l + 6}" y="{h - b - 8}" fill="#555">outlined = 2-lane runs; S6-N1/S6-T1 = preregistered protocol, others = amendment 1</text>')
    out.append("</svg>")
    open(path, "w").write("\n".join(out))


def main(ids):
    os.makedirs(OUT, exist_ok=True)
    rows = []
    for i in ids:
        r = summarize(json.load(open(os.path.join(RUNS, f"{i}.json"))))
        r["label"] = f'{r["run"]} ({ {"T": "TaskRail", "N": "native", "M": "native+subagents"}[r["arm"]] })'
        rows.append(r)
    json.dump(rows, open(os.path.join(OUT, "summary.json"), "w"), indent=1)
    bars("Whole-system tokens (all sessions, provider-reported)", rows, "tokens", "{:,}", os.path.join(OUT, "fig_tokens.svg"))
    bars("Verified deliverables (hidden check)", rows, "verified", "{}", os.path.join(OUT, "fig_verified.svg"))
    bars("Tokens per verified deliverable", rows, "tokens_per_verified", "{:,}", os.path.join(OUT, "fig_tok_per_verified.svg"))
    bars("Largest single prompt (tokens)", rows, "largest_prompt", "{:,}", os.path.join(OUT, "fig_largest_prompt.svg"))
    growth(rows, os.path.join(OUT, "fig_prompt_growth.svg"))
    scatter(rows, os.path.join(OUT, "fig_verified_vs_tokens.svg"))
    for r in rows:
        print(json.dumps({k: v for k, v in r.items() if k not in ("sessions_detail", "per_lane", "budget")}))


if __name__ == "__main__":
    main(sys.argv[1:])
