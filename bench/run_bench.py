#!/usr/bin/env python3
"""Minimal A/B harness: run the same tasks through two or more "arms" and record what happened.

    python bench/run_bench.py --arms bench/arms.json --runs 5 --out bench/results/my-run [--tasks bench/tasks] [--seed 0]

An arm is a command. Per run the harness copies a task's fixture into a fresh work dir, runs the arm, measures
wall-clock latency, then runs the task's check.py (success = exit 0). Token usage is whatever the arm reports in the
JSON file named by $TASKRAIL_USAGE_FILE: {"input", "cached", "output"} (cached = cache-read tokens). A run with no
usage file is counted as MISSING, never as zero. Cost is computed ONLY when the arm declares its prices; otherwise
it is reported as n/a. Nothing here estimates or assumes a result.

Arm fields (arms.json: {"arms": {"name": {...}}}):
  cmd              argv list. Placeholders: {python} {bench_dir} {task_file} {task_text} {task_dir} {workdir}
  env              extra environment variables
  timeout_s        per-run wall-clock limit (default 1800)
  prices_usd_per_1m  {"input": x, "cached": y, "output": z}; omit for subscription or unknown prices
  cached_in_input  true if the reported "input" already includes cache-read tokens (OpenAI style); default false
  synthetic        true marks a plumbing self-test; the report is stamped SYNTHETIC and must not be quoted
"""
from __future__ import annotations

import argparse, json, os, pathlib, random, shutil, statistics, subprocess, sys, time


def load_tasks(root):
    tasks = []
    for d in sorted(pathlib.Path(root).iterdir()):
        if (d / "task.md").is_file() and (d / "check.py").is_file() and (d / "fixture").is_dir():
            tasks.append(d)
    return tasks


def read_usage(path, cached_in_input=False):
    try:
        u = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        i, c, o = int(u.get("input", 0)), int(u.get("cached", 0)), int(u.get("output", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return {"input": i, "cached": c, "output": o, "total": i + (0 if cached_in_input else c) + o,
            "source": u.get("source", "")}


def cost_usd(usage, arm):
    p = arm.get("prices_usd_per_1m")
    if not p or usage is None:
        return None
    fresh = usage["input"] - (usage["cached"] if arm.get("cached_in_input") else 0)
    return (fresh * p["input"] + usage["cached"] * p["cached"] + usage["output"] * p["output"]) / 1e6


def one_run(task, name, arm, idx, out):
    run_dir = pathlib.Path(out) / "runs" / f"{task.name}__{name}__{idx}"
    work = run_dir / "work"
    shutil.copytree(task / "fixture", work)
    usage_file = run_dir / "usage.json"
    sub = {"{python}": sys.executable, "{bench_dir}": str(pathlib.Path(__file__).resolve().parent),
           "{task_file}": str((task / "task.md").resolve()), "{task_dir}": str(task.resolve()), "{workdir}": str(work.resolve()),
           "{task_text}": (task / "task.md").read_text(encoding="utf-8")}
    argv = []
    for a in arm["cmd"]:
        for k, v in sub.items():
            a = a.replace(k, v)
        argv.append(a)
    env = {**os.environ, **{k: str(v) for k, v in (arm.get("env") or {}).items()}, "TASKRAIL_USAGE_FILE": str(usage_file.resolve()),
           "BENCH_TASK_DIR": str(task.resolve()), "BENCH_WORKDIR": str(work.resolve()),
           "BENCH_CHECK_CMD": subprocess.list2cmdline([sys.executable, str((task / "check.py").resolve()), str(work.resolve())])}
    t0, timed_out = time.perf_counter(), False
    try:
        p = subprocess.run(argv, cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=arm.get("timeout_s", 1800))
        rc, tail = p.returncode, ((p.stderr or "") + (p.stdout or ""))[-400:]
    except subprocess.TimeoutExpired:
        rc, tail, timed_out = None, "timed out", True
    except OSError as ex:
        rc, tail = None, f"could not start: {ex}"
    latency = time.perf_counter() - t0
    chk = subprocess.run([sys.executable, str(task / "check.py"), str(work)], cwd=work, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=300)
    usage = read_usage(usage_file, arm.get("cached_in_input", False))
    (run_dir / "agent_tail.txt").write_text(tail, encoding="utf-8")
    return {"task": task.name, "arm": name, "run": idx, "success": chk.returncode == 0, "agent_exit": rc, "timed_out": timed_out,
            "latency_s": round(latency, 3), "usage": usage, "cost_usd": cost_usd(usage, arm), "check_output": chk.stdout.strip()[-200:]}


def summarize(rows, arms):
    out = {}
    for name in arms:
        r = [x for x in rows if x["arm"] == name]
        u = [x for x in r if x["usage"]]
        c = [x["cost_usd"] for x in r if x["cost_usd"] is not None]
        lat = [x["latency_s"] for x in r]
        out[name] = {"runs": len(r), "successes": sum(x["success"] for x in r),
                     "success_rate": round(sum(x["success"] for x in r) / len(r), 4) if r else None,
                     "runs_with_usage": len(u), "runs_missing_usage": len(r) - len(u),
                     "total_tokens_sum": sum(x["usage"]["total"] for x in u) if u else None,
                     "cache_read_tokens_sum": sum(x["usage"]["cached"] for x in u) if u else None,
                     "input_tokens_sum": sum(x["usage"]["input"] for x in u) if u else None,
                     "output_tokens_sum": sum(x["usage"]["output"] for x in u) if u else None,
                     "cost_usd_sum": round(sum(c), 6) if c else None, "runs_with_cost": len(c),
                     "latency_s_median": round(statistics.median(lat), 3) if lat else None,
                     "latency_s_total": round(sum(lat), 3) if lat else None}
    return out


def render(summary, rows, meta):
    L = ["# Benchmark report", ""]
    if meta["synthetic"]:
        L += ["**SYNTHETIC SELF-TEST. The agents in this run fabricate their usage numbers. This only proves the harness works. "
              "Do not quote any figure below as a result.**", ""]
    L += [f"tasks: {', '.join(meta['tasks'])} | runs per task per arm: {meta['runs']} | seed: {meta['seed']} | arms: {', '.join(summary)}", ""]
    if meta["runs"] * len(meta["tasks"]) < 20:
        L += [f"Only {meta['runs'] * len(meta['tasks'])} runs per arm: far too few to support any conclusion about differences between arms.", ""]
    f = lambda v, nd=None: "n/a" if v is None else (f"{v:,}" if nd is None else f"{v:,.{nd}f}")
    L += ["| arm | runs | success | total tokens | cache-read tokens | cost USD | median latency s | runs missing usage |", "|---|---|---|---|---|---|---|---|"]
    for n, s in summary.items():
        L.append(f"| {n} | {s['runs']} | {s['successes']}/{s['runs']} | {f(s['total_tokens_sum'])} | {f(s['cache_read_tokens_sum'])} | "
                 f"{f(s['cost_usd_sum'], 4) if s['cost_usd_sum'] is not None else 'n/a'} | {f(s['latency_s_median'], 2)} | {s['runs_missing_usage']} |")
    L += ["", "Token and cost sums cover only runs that reported usage. Cost is list-price x provider-reported tokens, not an invoice, "
          "and is n/a for arms without declared prices (e.g. subscriptions). Latency includes the arm's own setup. Per-run rows: results.jsonl.", ""]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arms", required=True); ap.add_argument("--runs", type=int, default=3); ap.add_argument("--out", required=True)
    ap.add_argument("--tasks", default=str(pathlib.Path(__file__).parent / "tasks")); ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    arms = json.loads(pathlib.Path(a.arms).read_text(encoding="utf-8"))["arms"]
    tasks = load_tasks(a.tasks)
    if not tasks or not arms or a.runs < 1:
        print("need at least one task, one arm and --runs >= 1"); return 2
    out = pathlib.Path(a.out)
    if (out / "results.jsonl").exists():
        print(f"{out} already has results; choose a new --out"); return 2
    out.mkdir(parents=True, exist_ok=True)
    plan = [(t, n, i) for t in tasks for n in arms for i in range(a.runs)]
    random.Random(a.seed).shuffle(plan)  # interleave arms so drift (load, rate limits, time of day) hits all arms alike
    rows = []
    with open(out / "results.jsonl", "w", encoding="utf-8") as fh:
        for k, (t, n, i) in enumerate(plan, 1):
            r = one_run(t, n, arms[n], i, out); r["order"] = k; rows.append(r)
            fh.write(json.dumps(r) + "\n"); fh.flush()
            print(f"[{k}/{len(plan)}] {t.name} {n} #{i}: {'ok' if r['success'] else 'FAIL'} {r['latency_s']}s", flush=True)
    summary = summarize(rows, arms)
    meta = {"tasks": [t.name for t in tasks], "runs": a.runs, "seed": a.seed, "synthetic": any(v.get("synthetic") for v in arms.values())}
    (out / "summary.json").write_text(json.dumps({"meta": meta, "arms": summary}, indent=1) + "\n", encoding="utf-8")
    (out / "summary.md").write_text(render(summary, rows, meta), encoding="utf-8")
    print((out / "summary.md").read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
