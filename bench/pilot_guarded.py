#!/usr/bin/env python3
"""Frozen paired pilot: native vs guarded execution, same model/tasks/checks. Reuses bench/run_bench.py's one_run.

    python bench/pilot_guarded.py --out RESULTS_DIR --blocks 5 --cap-usd 3.0 [--tasks-dir bench/tasks] [--smoke-task DIR]

Design (frozen in bench/pilot/PREREG.md before any measured run):
  - one model for every arm (the router's `cheap` tier on the `anthropic` account), same effort, same turn and token limits
  - arms: native | guarded (run_plan) | evidence (identical outputs sent once) | guarded+evidence
  - blocked randomization: each block runs every task x arm once in a seeded random order, so stopping early leaves arms balanced
  - hard spend cap enforced twice: the router refuses calls past the account credit, and no new block starts if the worst
    observed block cost would pass the cap
  - success = the task's own check.py, run by this harness after the agent exits (never the agent's claim)
  - refuses to start measured runs from a dirty git tree; writes freeze.json (commit, file hashes, prompts, settings)
All runs are recorded, including failures. No run is dropped or re-run after seeing results.
"""
from __future__ import annotations

import argparse, hashlib, json, os, pathlib, random, subprocess, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import run_bench  # noqa: E402

ARMS = {"native": [], "guarded": ["--guarded"], "evidence": ["--evidence-refs"], "guarded+evidence": ["--guarded", "--evidence-refs"]}
SETTINGS = dict(tier="cheap", account="anthropic", effort="low", max_turns=25, max_tokens=600000)


def sha_file(p):
    return hashlib.sha256(pathlib.Path(p).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def build_config(out, cap):
    """Private copy of the live router config: same prices/keys, but ONE account with a hard USD credit and its own ledger."""
    home = pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail")
    cfg = json.loads((home / "router.json").read_text(encoding="utf-8"))
    acct = dict(cfg["accounts"][SETTINGS["account"]])
    for k in ("env_file",):
        if acct.get(k):
            q = pathlib.Path(os.path.expanduser(acct[k]))
            acct[k] = str(q if q.is_absolute() else home / q)
    acct.update(limit="usd", credit_usd=cap, reserve_usd=0.0, spend_log=str((out / "pilot_spend.jsonl").resolve()))
    acct.pop("expires", None)
    cfg = {k: cfg[k] for k in ("usd_per_1m", "max_output_tokens_per_call") if k in cfg}
    cfg.update(tiers={"cheap": acct["tiers"]["cheap"]}, accounts={SETTINGS["account"]: acct}, default_account=SETTINGS["account"],
               spend_log=str((out / "pilot_spend.jsonl").resolve()))
    p = out / "pilot_router.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p, acct["tiers"]["cheap"], cfg["usd_per_1m"][acct["tiers"]["cheap"]]


def ledger_usd(out):
    p = out / "pilot_spend.jsonl"
    if not p.exists():
        return 0.0
    tot = 0.0
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("kind") == "settle":
            tot += r.get("usd") or 0
    return tot


def arms_json(out, cfg_path):
    env = dict(PATH=str(pathlib.Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8")
    arms = {}
    for n, flags in ARMS.items():
        cmd = ["{python}", "-m", "taskrail.router", "--task", "{task_file}", "--root", "{workdir}", "--config", str(cfg_path),
               "--account", SETTINGS["account"], "--tier", SETTINGS["tier"], "--effort", SETTINGS["effort"], "--max-turns", str(SETTINGS["max_turns"]),
               "--max-tokens", str(SETTINGS["max_tokens"]), "--guard-dir", "{workdir}/../guard", *flags]
        arms[n] = dict(cmd=cmd, env=env, timeout_s=900)
    return arms


def cert_stats(run_dir):
    p = run_dir / "guard" / "certificates.jsonl"
    d = dict(plans=0, plans_halted=0, plans_rejected=0, steps_executed=0, steps_reused=0, bypassed_model_requests=0)
    if p.exists():
        for ln in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(ln)
            if r.get("kind") == "plan":
                d["plans"] += 1
                d["plans_halted"] += r["status"] == "halted"
                d["plans_rejected"] += r["status"] == "rejected"
                d["steps_executed"] += r["executed"]
                d["steps_reused"] += r["reused"]
                d["bypassed_model_requests"] += r["bypassed_model_requests"]
    return d


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--blocks", type=int, default=5)
    ap.add_argument("--cap-usd", type=float, default=3.0)
    ap.add_argument("--tasks-dir", default=str(HERE / "tasks"))
    ap.add_argument("--seed", type=int, default=20261218)
    ap.add_argument("--smoke-task", help="run ONE throwaway task once per arm (excluded from results, counted against the cap), then exit")
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out).resolve()
    if (out / "results.jsonl").exists():
        print("results already exist here; choose a new --out"); return 2
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty and not a.smoke_task:
        print("refusing: tracked files are modified; commit first so the frozen code is identifiable\n" + dirty[:500]); return 2
    out.mkdir(parents=True, exist_ok=True)
    cfg_path, model, prices = build_config(out, a.cap_usd)
    arms = arms_json(out, cfg_path)
    tasks = [pathlib.Path(a.smoke_task)] if a.smoke_task else run_bench.load_tasks(a.tasks_dir)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    freeze = dict(commit=head, model=model, prices_usd_per_1m=prices, settings=SETTINGS, cap_usd=a.cap_usd, blocks=a.blocks, seed=a.seed,
                  arms=list(ARMS), tasks={t.name: {f.name: sha_file(f) for f in sorted(t.rglob("*")) if f.is_file() and "__pycache__" not in f.parts} for t in tasks},
                  code={f: sha_file(ROOT / f) for f in ("taskrail/router.py", "taskrail/guarded.py", "bench/run_bench.py", "bench/pilot_guarded.py")},
                  smoke=bool(a.smoke_task))
    (out / "freeze.json").write_text(json.dumps(freeze, indent=1), encoding="utf-8")
    rng = random.Random(a.seed)
    rows, worst_block = [], 0.0
    pa = {n: dict(prices_usd_per_1m=dict(input=prices["in"], cached=prices["cached"], output=prices["out"]), cached_in_input=True, **{k: v for k, v in arms[n].items()}) for n in arms}
    with open(out / "results.jsonl", "w", encoding="utf-8") as fh:
        for b in range(1 if a.smoke_task else a.blocks):
            spent0 = ledger_usd(out)
            if spent0 + max(worst_block * 1.3, 0.05) > a.cap_usd * 0.95:
                print(f"stopping before block {b}: spent ${spent0:.4f}, worst block ${worst_block:.4f}, cap ${a.cap_usd}")
                break
            order = [(t, n) for t in tasks for n in ARMS]
            rng.shuffle(order)
            for t, n in order:
                row = run_bench.one_run(t, n, pa[n], b, out)
                rd = out / "runs" / f"{t.name}__{n}__{b}"
                try:
                    raw = json.loads((rd / "usage.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    raw = {}
                row.update(block=b, calls=raw.get("calls"), usd_ledger=raw.get("usd"), cache_write=raw.get("cache_write"), guard=cert_stats(rd))
                rows.append(row)
                fh.write(json.dumps(row) + "\n"); fh.flush()
                print(f"block {b} {t.name:15s} {n:17s} ok={row['success']} calls={row['calls']} ${row['usd_ledger']} {row['latency_s']}s", flush=True)
            worst_block = max(worst_block, ledger_usd(out) - spent0)
    print(f"total spent ${ledger_usd(out):.4f} of cap ${a.cap_usd}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
