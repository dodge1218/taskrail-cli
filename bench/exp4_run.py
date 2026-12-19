#!/usr/bin/env python3
"""Experiment 4 driver (frozen design: bench/exp4/PREREG.md): the unified architecture. Six supervision policies over the SAME incremental worker.

    python bench/exp4_run.py --out DIR --blocks 3 --cap-usd 5 --stop-usd 4.4 [--smoke-task p2_average]

Arms: A none | B self (one extra self-review turn) | C continuous (independent review after every work turn) | D periodic (review at every step boundary)
| E event (deterministic interrupts, retrieval only) | F adaptive (E + learned thresholds + allocated independent review on the stronger tier under a hierarchical budget).
Success = the task's hidden check.py run by this harness. The hidden check is also run (verifier-only) at every finish to label interventions.
"""
from __future__ import annotations

import argparse, concurrent.futures, json, os, pathlib, random, re, shutil, subprocess, sys, threading, uuid

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import pilot_guarded as pg  # noqa: E402
import run_bench  # noqa: E402

EXP4 = HERE / "exp4"
PROJ = {"p": "datamill", "s": "shiftplan", "c": "confcheck"}
ARMS = {"A_none": ["--supervise", "none"], "B_self": ["--supervise", "self"], "C_continuous": ["--supervise", "continuous"], "D_periodic": ["--supervise", "periodic"],
        "E_event": ["--supervise", "event"], "F_adaptive": ["--supervise", "adaptive", "--interrupt-log", "{out}/outcome_log.jsonl"]}
SETTINGS = dict(tier="cheap", account="anthropic", effort="low", max_turns=40, max_tokens=400000)


def assemble_tasks(out):
    root = out / "tasks"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(EXP4 / "tasks" / "check_lib.py", root / "check_lib.py")
    names = []
    for t in sorted(p for p in (EXP4 / "tasks").iterdir() if p.is_dir() and (p / "task.md").is_file()):
        d = root / t.name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(EXP4 / "projects" / PROJ[t.name[0]], d / "fixture", ignore=shutil.ignore_patterns("__pycache__"))
        if (t / "overlay").exists():
            shutil.copytree(t / "overlay", d / "fixture", dirs_exist_ok=True)
        shutil.copy(t / "task.md", d / "task.md")
        shutil.copy(t / "check.py", d / "check.py")
        names.append(t.name)
    return root, names


def arms_json(cfg_path, out):
    env = dict(PATH=str(pathlib.Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8")
    arms = {}
    for n, flags in ARMS.items():
        cmd = ["{python}", "-m", "taskrail.router", "--task", "{task_file}", "--root", "{workdir}", "--config", str(cfg_path), "--account", SETTINGS["account"],
               "--tier", SETTINGS["tier"], "--effort", SETTINGS["effort"], "--max-turns", str(SETTINGS["max_turns"]), "--max-tokens", str(SETTINGS["max_tokens"]),
               "--mode", "incremental", "--history-dir", "docs/history", "--stats-file", "{workdir}/../stats.json", "--guard-dir", "{workdir}/../guard",
               *[f.replace("{out}", str(out)) for f in flags]]
        arms[n] = dict(cmd=cmd, env=env, timeout_s=900)
    return arms


def analyse(run_dir):
    d = dict(worker_calls=None, review_calls=0, review_tokens=0, truth_first=None, truth_n=0, interventions=[], hot=[], forced_advances=0, step_done_calls=0, models={})
    try:
        st = json.loads((run_dir / "stats.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return d
    calls = st.get("calls") or []
    d["worker_calls"] = sum(1 for c in calls if not c["tag"].startswith("rev."))
    d["review_calls"] = sum(1 for c in calls if c["tag"].startswith("rev."))
    d["review_tokens"] = st.get("review_tokens", 0)
    tf = st.get("truth_at_finish") or []
    d["truth_n"] = len(tf)
    d["truth_first"] = tf[0]["ok"] if tf else None
    d["truth_first_tags"] = tf[0]["tags"] if tf else []
    d["interventions"] = st.get("interventions", [])
    d["hot"] = [x.get("hot") for x in st.get("interrupts", [])]
    d.update(forced_advances=st.get("forced_advances", 0), step_done_calls=st.get("step_done_calls", 0))
    return d


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--blocks", type=int, default=3)
    ap.add_argument("--cap-usd", type=float, default=5.0)
    ap.add_argument("--stop-usd", type=float, default=4.4)
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument("--arms", help="comma-separated subset")
    ap.add_argument("--suffix", default="")
    ap.add_argument("--smoke-task")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out).resolve()
    res_name = "smoke.jsonl" if a.smoke_task else f"results{a.suffix}.jsonl"
    if (out / res_name).exists():
        print("results already exist here; choose a new --out"); return 2
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty and not a.smoke_task:
        print("refusing: tracked files are modified; commit first\n" + dirty[:500]); return 2
    out.mkdir(parents=True, exist_ok=True)
    pg.SETTINGS.update(SETTINGS)
    cfg_path, model, prices = pg.build_config(out, a.cap_usd) if not (out / "pilot_router.json").exists() else (out / "pilot_router.json", None, None)
    cfgd = json.loads(cfg_path.read_text(encoding="utf-8"))
    model = cfgd["tiers"]["cheap"]; prices = cfgd["usd_per_1m"][model]
    troot, names = assemble_tasks(out)
    tasks = [troot / (a.smoke_task or n) for n in ([a.smoke_task] if a.smoke_task else names)]
    arms = arms_json(cfg_path, out)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    freeze = dict(commit=head, worker_model=model, reviewer_tiers=cfgd["accounts"][SETTINGS["account"]]["tiers"], prices_usd_per_1m={m: cfgd["usd_per_1m"][m] for m in cfgd["usd_per_1m"] if m in cfgd["accounts"][SETTINGS["account"]]["tiers"].values()},
                  settings=SETTINGS, cap_usd=a.cap_usd, stop_usd=a.stop_usd, blocks=a.blocks, seed=a.seed, arms=ARMS, smoke=bool(a.smoke_task),
                  hashes={str(f.relative_to(HERE)).replace("\\", "/"): pg.sha_file(f) for f in sorted(EXP4.rglob("*")) if f.is_file() and "__pycache__" not in f.parts},
                  code={f: pg.sha_file(ROOT / f) for f in ("taskrail/router.py", "taskrail/bounded.py", "taskrail/interrupts.py", "taskrail/context.py", "bench/run_bench.py", "bench/exp4_run.py")})
    (out / ("freeze_smoke.json" if a.smoke_task else f"freeze{a.suffix}.json")).write_text(json.dumps(freeze, indent=1), encoding="utf-8")
    rng = random.Random(a.seed)
    pa = {n: dict(prices_usd_per_1m=dict(input=prices["in"], cached=prices["cached"], output=prices["out"]), cached_in_input=True, **arms[n]) for n in arms}
    lock = threading.Lock()
    fh = open(out / res_name, "w", encoding="utf-8")
    arm_names = a.arms.split(",") if a.arms else list(ARMS)
    units = []
    for rnd in range(1 if a.smoke_task else a.blocks):
        ts = list(tasks)
        rng.shuffle(ts)
        units += [(rnd, t) for t in ts]
    worst, before = 0.0, pg.ledger_usd(out)
    for b, t in units:
        s0 = pg.ledger_usd(out)
        if s0 + max(worst * 1.25, 0.03) > a.stop_usd:
            print(f"stopping before round {b} task {t.name}: spent ${s0:.3f}, worst unit ${worst:.3f}, stop ${a.stop_usd}"); break
        order = [(t, n) for n in arm_names]
        rng.shuffle(order)

        def work(item):
            t, n = item
            nonce = uuid.uuid4().hex[:12]
            arm = {**pa[n], "env": {**pa[n]["env"], "TASKRAIL_CACHE_NONCE": nonce, "BENCH_RUN": f"{t.name}__{n}__{b}"}}
            row = run_bench.one_run(t, n, arm, b, out)
            rd = out / "runs" / f"{t.name}__{n}__{b}"
            try:
                raw = json.loads((rd / "usage.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            an = analyse(rd)
            chk = subprocess.run([sys.executable, str(t / "check.py"), str(rd / "work")], cwd=rd / "work", capture_output=True, text=True, errors="replace")
            (rd / "check_full.txt").write_text(chk.stdout, encoding="utf-8")
            an["violations"] = re.findall(r"VIOLATION (\w+)", chk.stdout)
            row.update(block=b, calls=raw.get("calls"), usd_ledger=raw.get("usd"), cache_write=raw.get("cache_write"), analysis=an)
            with lock:
                fh.write(json.dumps(row) + "\n"); fh.flush()
                print(f"b{b} {t.name:15s} {n:13s} ok={row['success']} calls={row['calls']} rev={an['review_calls']} ${row['usd_ledger']} {row['latency_s']}s viol={an['violations']} first_ok={an['truth_first']}", flush=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
            list(ex.map(work, order))
        worst = max(worst, pg.ledger_usd(out) - s0)
    print(f"total spent ${pg.ledger_usd(out):.4f} of cap ${a.cap_usd} (before this stage ${before:.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
