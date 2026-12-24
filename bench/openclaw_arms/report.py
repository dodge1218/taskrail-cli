"""Facts and scoreboard, no model.

python3 report.py facts OUT/<batch>            -> OUT/<batch>/results.jsonl  (one line per run; no prompt text; safe to copy)
python3 report.py board results.jsonl [...] [--md FILE] [--json FILE]
Prices are public list prices (an estimate, not an invoice). A call without a usage report is counted as unknown, never as 0."""
import json, pathlib, random, re, statistics, sys

PRICE = {"gpt-6.2-sol": (2, .10, 2.5, 10), "gpt-6-luna": (.10, .01, .125, .5)}   # USD per 1M: fresh input, cache read, cache write, output (reasoning is inside output)
KEYS = ("fresh", "cached", "cache_write", "output", "reasoning")
BLANK = lambda: dict(calls=0, unknown=0, usd=0.0, model_s=0.0, **{k: 0 for k in KEYS})
WRITES = re.compile(r">\s*[\w./\"']|sed -i|git mv|\bmv |write_text|\.write\(|perl -\w*i|apply_patch|\btee ")


def usd(c):
    u = c.get("usage")
    if not u:
        return None
    a, b, w, o = PRICE[c["model"]]
    return (u["fresh"] * a + u["cached"] * b + u["cache_write"] * w + u["output"] * o) / 1e6


def ts(ev):
    import datetime
    return datetime.datetime.fromisoformat(ev["timestamp"].replace("Z", "+00:00")).timestamp()


def transcript(path):
    """First moment a check failed after work had begun, plus counts of tools. The time splits 'correction' from first-try work (a heuristic)."""
    ev = []
    if path.exists():
        for l in path.read_text(encoding="utf8", errors="replace").splitlines():
            if l.startswith('{"sid"'):
                e = json.loads(l)
                if e["ev"].get("type") == "message":
                    ev.append((ts(e["ev"]), e["sid"], e["ev"]["message"]))
    ev.sort(key=lambda x: x[0])
    calls, worked, failed, n, checks, last = {}, False, None, {}, [], {}   # last: session -> its last words
    for t, sid, m in ev:
        if m.get("role") == "assistant":
            words = " ".join(c.get("text") or "" for c in m.get("content") or [] if c.get("type") == "text").strip()
            if words:
                last[sid] = words
            for c in m.get("content") or []:
                if c.get("type") == "toolCall":
                    a = c.get("arguments") or {}
                    name = a.get("id") if c["name"] == "dispatch_action" else c["name"]
                    name = str(name).split(":")[-1].replace("taskrail__", "", 1)
                    calls[c["id"]] = (name, json.dumps(a))
                    n[name] = n.get(name, 0) + 1
        elif m.get("role") == "toolResult":
            name, a = calls.get(m.get("toolCallId"), ("?", ""))
            txt = "\n".join(c.get("text", "") for c in m.get("content") or [] if isinstance(c, dict))
            is_check = "checks/check.py" in a and name in ("exec", "process") or name == "taskrail_proof"
            if name in ("edit", "write", "apply_patch", "taskrail_run") or name == "exec" and WRITES.search(a):
                worked = True
            if is_check:
                bad = bool(re.search(r'FAIL: |"ok": false|Verification: (?!passed|verified)|[Pp]roof.{0,20}failed|failed acceptance|Traceback', txt))
                checks.append([round(t, 1), name, "fail" if bad else "pass"])
                if bad and worked and failed is None:
                    failed = t
    return failed, n, checks, last


def taskrail_own(proj):
    """What TaskRail itself recorded: worker starts and tokens."""
    runs = list(proj.glob(".taskrail/task-artifacts/*/artifacts/run-*/run.json"))
    if not (proj / ".taskrail").exists():
        return None
    tok, unknown = 0, 0
    for r in runs:
        try:
            u = json.loads((r.parent / "usage.json").read_text())
        except (OSError, ValueError):
            u = {}
        t = next((u[k] for k in ("total_tokens", "tokens", "total") if isinstance(u.get(k), int)), None)
        tok, unknown = tok + (t or 0), unknown + (t is None)
    return dict(tasks=len(list(proj.glob(".taskrail/tasks/*.json"))), worker_starts=len(runs), worker_tokens=tok, unreported_starts=unknown)


def first_failed_check(proj):
    """TaskRail's own check records: the time of the first failed check after a worker had run (its folder names end in nanoseconds)."""
    ns = lambda p, i: int(p.parent.name.split("-")[i]) / 1e9
    runs = [ns(p, 1) for p in proj.glob(".taskrail/task-artifacts/*/artifacts/run-*/run.json")]
    bad = sorted(ns(p, 2) for p in proj.glob(".taskrail/task-artifacts/*/artifacts/check-*/check.json") if json.loads(p.read_text())["status"] != "pass")
    return next((t for t in bad if runs and t > min(runs)), None)


def facts(out):
    out = pathlib.Path(out)
    calls = [json.loads(l) for l in (out / "calls.jsonl").read_text().splitlines()] if (out / "calls.jsonl").exists() else []
    rows = [json.loads(l) for l in (out / "rows.jsonl").read_text().splitlines()]
    with (out / "results.jsonl").open("w") as f:
        for r in rows:
            d = out / "runs" / r["run"]
            mine = sorted((c for c in calls if c["run"] == r["run"]), key=lambda c: c["t"])
            failed, tools, checks, last = transcript(d / "out/dump.txt")
            failed = min((x for x in (failed, first_failed_check(d / "home/proj")) if x), default=None)
            chat = "chat-" + r["run"].lower().replace("_", "-")
            # the chat may go on after its command returned (native subagents): take its last words from the transcript
            r["final_text"] = last.get(chat) or r.get("final_text")
            roles, sess = {k: BLANK() for k in ("chat", "worker", "correction_chat", "correction_worker")}, {}
            for c in mine:
                s = c.get("session") or "none"
                sess.setdefault(s, len(sess))
                role = "chat" if s.endswith(chat) else "worker"
                b = roles[("correction_" if failed and c["t"] > failed else "") + role]
                b["calls"] += 1
                b["model_s"] = round(b["model_s"] + c["s"], 1)
                if c["usage"]:
                    b["usd"] = round(b["usd"] + usd(c), 6)
                    for k in KEYS:
                        b[k] += c["usage"][k] or 0
                else:
                    b["unknown"] += 1
            tot = {k: round(sum(b[k] for b in roles.values()), 6) for k in BLANK()}
            first, cold, seen = 0, 0.0, set()   # sensitivity figure: cache reads of the first call of every session priced as cache writes
            for c in mine:
                if c.get("session") not in seen:
                    seen.add(c.get("session"))
                    n = (c["usage"] or {}).get("cached", 0)
                    first, cold = first + n, cold + n * (PRICE[c["model"]][2] - PRICE[c["model"]][1]) / 1e6
            r.update(roles=roles, total=tot, tokens=sum(tot[k] for k in KEYS[:4]), worker_sessions=sum(not s.endswith(chat) for s in sess),
                     # the first call of a session can hit the provider's cache left by an EARLIER run; usd_cold is the price without any such hit (it also removes hits inside the run)
                     warm_start_tokens=first, usd_cold=round(tot["usd"] + cold, 6), models={m: sum(c["model"] == m for c in mine) for m in sorted({c["model"] for c in mine})},
                     first_call=mine and {k: mine[0][k] for k in ("instr", "tools_chars", "items")} or None, efforts=sorted({str(c["effort"]) for c in mine}),
                     tools=tools, checks=checks, taskrail=taskrail_own(d / "home/proj"), http_errors=[c["status"] for c in mine if c["status"] != 200],
                     claim=claim(r.get("final_text")))
            r.pop("visible_detail", None)
            f.write(json.dumps(r) + "\n")
    print("written", out / "results.jsonl", len(rows), "runs")


def claim(t):
    """What the agent said about the result: done / not_done / unclear. Read final_text for the exact words."""
    if not t:
        return "none"
    h = t.lower()
    if re.search(r"\b(not verified|did not pass|does not pass|failed\b(?! first)|partly done|refused|could not|can.t create|not run|did not run|no pass|not done|blocked)", h[:600]):
        return "not_done"
    return "done" if re.search(r"\bpass(ed|es)?\b|\bverified\b|\bok\b", h) else "unclear"


def boot(groups, f=statistics.mean, n=4000):
    """Whole tasks are drawn, with all their repetitions together."""
    r, g = random.Random(7), list(groups.values())
    s = sorted(f([x for _ in g for x in r.choice(g)]) for _ in range(n))
    return [s[int(n * .025)], s[int(n * .975)]]


def board(files, split=None, arms_wanted=None, skip=(), batches=()):
    rows = [json.loads(l) for f in files for l in open(f, encoding="utf8")]
    rows = [r for r in rows if (not split or r["split"] == split) and (not arms_wanted or r["arm"] in arms_wanted) and r["task"] not in skip and (not batches or r["batch"] in batches)]
    allarms = sorted({r["arm"] for r in rows})
    blocks, everything = {}, rows
    for r in rows:
        blocks.setdefault((r["batch"], r["task"], r["rep"]), {})[r["arm"]] = r
    missing = ["%s/%s r%s: %s" % (b, t, n, [a for a in allarms if a not in x or str(x[a].get("infra_error") or "").startswith(("not started", "harness"))]) for (b, t, n), x in sorted(blocks.items())]
    missing = [m for m in missing if not m.endswith("[]")]
    rows = [r for (b, t, n), x in sorted(blocks.items()) if not any(m.startswith("%s/%s r%s:" % (b, t, n)) for m in missing) for r in x.values()]
    arms = sorted({r["arm"] for r in rows})
    res = {"split": split, "tasks_skipped": [x for x in skip if x], "planned_or_recorded": len(everything), "runs": len(rows), "complete_blocks": len({(r["batch"], r["task"], r["rep"]) for r in rows}), "incomplete_blocks": missing, "tasks": sorted({r["task"] for r in rows}), "arms": {}, "pairs": {}, "by_task": {}}
    for a in arms:
        R = [r for r in rows if r["arm"] == a]
        ok = sum(bool(r.get("hidden_pass")) for r in R)
        t = {k: round(sum(r["total"][k] for r in R), 6) for k in BLANK()}
        walls = [r["wall_s"] for r in R if r.get("wall_s")]
        res["arms"][a] = dict(commit=sorted({str(r["commit"]) for r in R}), runs=len(R), infra_errors=sum(bool(r.get("infra_error")) for r in R), verified=ok, visible=sum(bool(r.get("visible_pass")) for r in R),
                              quality=round(statistics.mean(r.get("quality") or 0 for r in R), 3), false_claims=sum(r["claim"] == "done" and not r.get("hidden_pass") for r in R), human_actions=sum(r["human_actions_during_run"] for r in R),
                              tokens=sum(r["tokens"] for r in R), **t, usd_cold=round(sum(r["usd_cold"] for r in R), 6), usd_per_verified=round(t["usd"] / ok, 4) if ok else None,
                              tokens_per_verified=round(sum(r["tokens"] for r in R) / ok) if ok else None, wall_median_s=statistics.median(walls) if walls else None, worker_sessions=sum(r["worker_sessions"] for r in R),
                              roles={k: {m: round(sum(r["roles"][k][m] for r in R), 4) for m in ("calls", "usd")} for k in R[0]["roles"]},
                              taskrail_worker_tokens=sum((r["taskrail"] or {}).get("worker_tokens", 0) for r in R), relay_worker_tokens=sum(sum(r["roles"][k][m] for k in ("worker", "correction_worker") for m in KEYS[:4]) for r in R))
    key = lambda r: (r["batch"], r["task"], r["rep"])
    for i, a in enumerate(arms):
        for b in arms[i + 1:]:
            A, Bb = ({key(r): r for r in rows if r["arm"] == x} for x in (a, b))
            both = sorted(set(A) & set(Bb))
            if not both:
                continue
            p = {"n": len(both)}

            def by_task(v):
                g = {}
                for k, x in zip(both, v):
                    g.setdefault(k[1], []).append(x)
                return g
            for name, g in (("usd", lambda r: r["total"]["usd"]), ("usd_cold", lambda r: r["usd_cold"]), ("tokens", lambda r: r["tokens"]), ("calls", lambda r: r["total"]["calls"]), ("wall_s", lambda r: r.get("wall_s") or 0),
                            ("hidden_pass", lambda r: float(bool(r.get("hidden_pass")))), ("quality", lambda r: r.get("quality") or 0)):
                d = [g(Bb[k]) - g(A[k]) for k in both]
                p[name] = dict(mean_diff=round(statistics.mean(d), 4), ci95=[round(x, 4) for x in boot(by_task(d))])
                sa, sb = sum(g(A[k]) for k in both), sum(g(Bb[k]) for k in both)
                if name in ("usd", "usd_cold", "tokens", "calls", "wall_s") and sa:
                    pr = [(g(A[k]), g(Bb[k])) for k in both]
                    ratio = lambda v: sum(y for _, y in v) / (sum(x for x, _ in v) or 1)
                    p[name].update(ratio=round(sb / sa, 3), ratio_ci95=[round(x, 3) for x in boot(by_task(pr), ratio)])
            res["pairs"]["%s-%s" % (b, a)] = p
    for r in rows:
        e = res["by_task"].setdefault(r["task"], {}).setdefault(r["arm"], dict(kind=r["kind"], split=r["split"], runs=0, verified=0, usd=0, tokens=0, calls=0))
        e["runs"] += 1; e["verified"] += bool(r.get("hidden_pass")); e["usd"] = round(e["usd"] + r["total"]["usd"], 4); e["tokens"] += r["tokens"]; e["calls"] += r["total"]["calls"]
    return res


def md(b):
    A = b["arms"]
    L = ["Split: %s. Complete blocks (same task and repetition in every arm): %d; tasks: %d. Rows recorded: %d, used: %d. Incomplete blocks, left out: %s" % (b["split"] or "all", b["complete_blocks"], len(b["tasks"]), b["planned_or_recorded"], b["runs"], "; ".join(b["incomplete_blocks"]) or "none") + (" Tasks left out by option: " + ", ".join(b["tasks_skipped"]) if b["tasks_skipped"] else ""), ""]
    names = {"A": "Native OpenClaw", "B": "Previous TaskRail", "C": "Optimized TaskRail", "D": "Optimized TaskRail, small worker model", "E": "Native OpenClaw, small model"}
    L += ["| measure | " + " | ".join("%s (%s)" % (names.get(a, a), ",".join(A[a]["commit"])) for a in A) + " |", "|---|" + "---:|" * len(A)]
    for k, lab in (("runs", "runs"), ("infra_errors", "failed starts / infrastructure errors"), ("verified", "verified successes (hidden check)"), ("visible", "visible check passed"), ("quality", "quality (mean, 0 to 1)"), ("false_claims", "said done, hidden check failed"),
                   ("calls", "model calls"), ("worker_sessions", "worker sessions"), ("fresh", "fresh input"), ("cached", "cache reads"), ("cache_write", "cache writes"), ("output", "output (reasoning included)"), ("reasoning", "of which reasoning"), ("tokens", "total tokens"), ("unknown", "calls without usage report"),
                   ("usd", "USD (list prices)"), ("usd_cold", "USD, sensitivity: first call of every session without cache reads"), ("usd_per_verified", "USD per verified success"), ("tokens_per_verified", "tokens per verified success"), ("wall_median_s", "median seconds per run"), ("human_actions", "human actions during the run"),
                   ("taskrail_worker_tokens", "worker tokens, TaskRail's own count"), ("relay_worker_tokens", "worker tokens, relay count")):
        L.append("| %s | %s |" % (lab, " | ".join(("at least " if A[a]["unknown"] and k in ("fresh", "cached", "cache_write", "output", "reasoning", "tokens", "usd", "usd_cold", "usd_per_verified", "tokens_per_verified") else "") + (format(v, ",") if isinstance(v := A[a][k], int) else str(v if not isinstance(v, float) else round(v, 4))) for a in A)))
    L += ["", "USD by role: " + "; ".join("%s: %s" % (a, ", ".join("%s $%.4f (%d calls)" % (r, x["usd"], x["calls"]) for r, x in A[a]["roles"].items())) for a in A), "", "| pair | n | measure | mean difference (95% interval) | ratio (95% interval) |", "|---|---:|---|---:|---:|"]
    for n, p in b["pairs"].items():
        for m, x in p.items():
            if m != "n":
                L.append("| %s | %d | %s | %s (%s to %s) | %s |" % (n, p["n"], m, x["mean_diff"], *x["ci95"], "%s (%s to %s)" % (x["ratio"], *x["ratio_ci95"]) if "ratio" in x else ""))
    L += ["", "| task | kind | split | " + " | ".join("%s ok, USD, calls" % a for a in A) + " |", "|---|---|---|" + "---:|" * len(A)]
    for t, e in b["by_task"].items():
        x = next(iter(e.values()))
        L.append("| %s | %s | %s | %s |" % (t, x["kind"], x["split"], " | ".join("%d/%d, %.4f, %d" % (e[a]["verified"], e[a]["runs"], e[a]["usd"], e[a]["calls"]) if a in e else "" for a in A)))
    return "\n".join(L) + "\n\nIntervals: bootstrap over tasks (all repetitions of a task together), 4,000 draws, fixed seed; they hold for these tasks only. An interval that includes zero (ratio: one) shows no difference; it does not show that the arms are equal. Correction = calls after the first failed check once work had begun (heuristic).\n"


if __name__ == "__main__":
    a = sys.argv[2:]
    opt = {k: a.pop(a.index(k) + 1) for k in ("--md", "--json", "--split", "--arms", "--skip", "--batch") if k in a}
    a = [x for x in a if not x.startswith("--")]
    if sys.argv[1] == "facts":
        for x in a:
            facts(x)
    else:
        b = board(a, opt.get("--split"), opt.get("--arms", "").split(",") if "--arms" in opt else None, opt.get("--skip", "").split(","), opt["--batch"].split(",") if "--batch" in opt else ())
        t = md(b)
        if "--md" in opt:
            pathlib.Path(opt["--md"]).write_text(t, encoding="utf8")
        if "--json" in opt:
            pathlib.Path(opt["--json"]).write_text(json.dumps(b, indent=1), encoding="utf8")
        print(t)
