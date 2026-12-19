#!/usr/bin/env python3
"""Experiment 3 driver (frozen design: bench/exp3/PREREG.md). Four context architectures, same model, tools, permissions, tasks and checks.

    python bench/exp2_run.py --out DIR --blocks N --cap-usd 10 [--smoke-task NAME] [--only-block-order]

Arms: long (A: history preloaded, never compacted) | compact (B: ordinary compaction) | bounded (C) | bounded_guarded (D: C + run_plan on
mechanical nodes only). Success = the task's check.py run by this harness. Blocked randomization (every task x arm once per block),
hard USD cap through a private router config and its own ledger, freeze.json written before any measured run, nothing dropped or re-run.
"""
from __future__ import annotations

import argparse, concurrent.futures, json, os, pathlib, random, re, shutil, subprocess, sys, threading, uuid

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import pilot_guarded as pg  # noqa: E402
import run_bench  # noqa: E402

EXP = HERE / "exp2"
EXP3 = HERE / "exp3"
ARMS = {"long": ["--mode", "long"], "compact": ["--mode", "compact", "--compact-at", "{compact_at}"], "bounded": ["--mode", "bounded"], "incremental": ["--mode", "incremental"], "incremental_cat": ["--mode", "incremental", "--catalog"]}
TASK_FACTS = {"late_fee": ["G1", "F1", "F9"], "credit_note": ["G2", "F9"], "export_json": ["G3", "F10", "F9"], "swiss_region": ["G4", "F2", "F7", "F11", "F9"],
              "proration": ["G5", "F1", "F9"], "due_dates": ["F5", "F9"]}
SETTINGS = dict(tier="cheap", account="anthropic", effort="low", max_turns=40, max_tokens=6000000)


def assemble_tasks(out, which):
    """Per task: fixture = exp2 project (+ extra history for the main set) + task overlay; check_lib beside the task dirs."""
    root = out / "tasks"
    root.mkdir(parents=True, exist_ok=True)
    tdir = EXP3 / ("tasks" if which == "main" else "tasks_duefix")
    shutil.copy(tdir / "check_lib.py", root / "check_lib.py")
    names = []
    for t in sorted(p for p in tdir.iterdir() if p.is_dir() and (p / "task.md").is_file()):
        d = root / t.name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(EXP / "project", d / "fixture", ignore=shutil.ignore_patterns("__pycache__"))
        if which == "main":
            shutil.copytree(EXP3 / "history_extra", d / "fixture" / "docs" / "history", dirs_exist_ok=True)
        if (t / "overlay").exists():
            shutil.copytree(t / "overlay", d / "fixture", dirs_exist_ok=True)
        shutil.copy(t / "task.md", d / "task.md")
        shutil.copy(t / "check.py", d / "check.py")
        names.append(t.name)
    return root, names


def arms_json(cfg_path, compact_at):
    env = dict(PATH=str(pathlib.Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8")
    arms = {}
    for n, flags in ARMS.items():
        cmd = ["{python}", "-m", "taskrail.router", "--task", "{task_file}", "--root", "{workdir}", "--config", str(cfg_path), "--account", SETTINGS["account"],
               "--tier", SETTINGS["tier"], "--effort", SETTINGS["effort"], "--max-turns", str(SETTINGS["max_turns"]), "--max-tokens", str(SETTINGS["max_tokens"]),
               "--history-dir", "docs/history", "--stats-file", "{workdir}/../stats.json", "--guard-dir", "{workdir}/../guard", *[f.replace("{compact_at}", str(compact_at)) for f in flags]]
        arms[n] = dict(cmd=cmd, env=env, timeout_s=1500)
    return arms


def analyse(run_dir, task, store_docs):
    """Per-run accounting: every call, retrieval operations, escalations, compactions, and what history was in context."""
    d = dict(calls=None, calls_over_100k=0, usd_tier_adjusted=None, mean_in=None, median_in=None, max_in=None, recalls=0, escalations=0, compactions=0, nodes=0, node_calls_by_tag={},
             facts_in_context=None, violations=[])
    try:
        st = json.loads((run_dir / "stats.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return d
    calls = st.get("calls") or []
    ins = sorted(c["input"] for c in calls)
    if ins:
        d.update(calls=len(calls), mean_in=round(sum(ins) / len(ins)), median_in=ins[len(ins) // 2], max_in=ins[-1])
    for c in calls:
        k = "compact" if c["tag"] == "compact" else ("node" if c["tag"].startswith("node") else "turn")
        d["node_calls_by_tag"][k] = d["node_calls_by_tag"].get(k, 0) + 1
    d.update(groups=len(st.get("groups", []) or []), step_done_calls=st.get("step_done_calls", 0), rebuilds=st.get("rebuilds", 0), forced_advances=st.get("forced_advances", 0))
    d.update(recalls=st.get("recalls", 0), escalations=st.get("escalations", 0), compactions=len(st.get("compactions", [])), nodes=len(st.get("nodes", [])))
    d["calls_over_100k"] = sum(1 for c in calls if c["input"] > 100000)
    # MODELED: Haiku 5.5 lists 5x prices for prompts over 100k tokens; the router ledger prices every call at the base rate
    d["usd_tier_adjusted"] = round(sum(c["usd"] * (5 if c["input"] > 100000 else 1) for c in calls), 6)
    if st["mode"] in ("long", "compact"):
        d["facts_in_context"] = {f: "initial" for f in TASK_FACTS[task]}
        if st.get("compactions"):
            summ = " ".join(c.get("summary", "") for c in st["compactions"])
            for f in TASK_FACTS[task]:
                src = FACTS[f][0]
                d["facts_in_context"][f] = "initial+summary_names_source" if src in summ else "initial_then_compacted"
    else:
        seen = set(st.get("seen_chunks", []))
        d["facts_in_context"] = {f: ("shown" if (FACTS[f][0] in {store_docs.get(c) for c in seen}) else "never_shown") for f in TASK_FACTS[task]}
    return d


sys.path.insert(0, str(EXP))
from facts import FACTS  # noqa: E402
sys.path.insert(0, str(EXP3))
from facts3 import FACTS as FACTS3  # noqa: E402
FACTS.update(FACTS3)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--blocks", type=int, default=4)
    ap.add_argument("--cap-usd", type=float, default=10.0)
    ap.add_argument("--seed", type=int, default=20261219)
    ap.add_argument("--set", choices=["main", "duefix"], default="main")
    ap.add_argument("--compact-at", type=int)
    ap.add_argument("--arms", help="comma-separated subset of arms (default: the four preregistered arms)")
    ap.add_argument("--suffix", default="", help="result-file suffix for exploratory follow-ups")
    ap.add_argument("--smoke-task", help="run ONE task once per arm (excluded from results, counted against the cap), then exit")
    ap.add_argument("--workers", type=int, default=4, help="runs executed concurrently within a unit (latency is then measured under load, equally for all arms)")
    ap.add_argument("--stop-usd", type=float, default=9.0, help="never start a block if spent + worst block would pass this")
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out).resolve()
    if (out / f"results_{a.set}{a.suffix}.jsonl").exists():
        print("results already exist here; choose a new --out"); return 2
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty and not a.smoke_task:
        print("refusing: tracked files are modified; commit first\n" + dirty[:500]); return 2
    out.mkdir(parents=True, exist_ok=True)
    pg.SETTINGS.update(SETTINGS)
    cfg_path, model, prices = pg.build_config(out, a.cap_usd) if not (out / "pilot_router.json").exists() else (out / "pilot_router.json", None, None)
    cfgd = json.loads(cfg_path.read_text(encoding="utf-8"))
    model = cfgd["tiers"]["cheap"]; prices = cfgd["usd_per_1m"][model]
    troot, names = assemble_tasks(out, a.set)
    compact_at = a.compact_at or (190000 if a.set == "main" else 90000)
    SETTINGS["compact_at"] = compact_at
    tasks = [troot / (a.smoke_task or n) for n in ([a.smoke_task] if a.smoke_task else names)]
    from taskrail import context  # noqa: E402
    store_docs = {c.id: c.doc for c in context.Store.from_dir(troot / tasks[0].name / "fixture", "docs/history").chunks.values()}
    arms = arms_json(cfg_path, compact_at)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    freeze = dict(commit=head, model=model, prices_usd_per_1m=prices, settings=SETTINGS, cap_usd=a.cap_usd, stop_usd=a.stop_usd, blocks=a.blocks, seed=a.seed,
                  arms={n: ARMS[n] for n in ARMS}, task_facts=TASK_FACTS, smoke=bool(a.smoke_task),
                  history_files=len(list((troot / tasks[0].name / "fixture" / "docs" / "history").rglob("*.md"))), set=a.set,
                  hashes={str(f.relative_to(HERE)).replace("\\", "/"): pg.sha_file(f) for d_ in (EXP, EXP3) for f in sorted(d_.rglob("*")) if f.is_file() and "__pycache__" not in f.parts},
                  code={f: pg.sha_file(ROOT / f) for f in ("taskrail/router.py", "taskrail/bounded.py", "taskrail/context.py", "taskrail/guarded.py", "bench/run_bench.py", "bench/pilot_guarded.py", "bench/exp3_run.py")})
    (out / (f"freeze_smoke_{a.set}.json" if a.smoke_task else f"freeze_{a.set}{a.suffix}.json")).write_text(json.dumps(freeze, indent=1), encoding="utf-8")
    rng = random.Random(a.seed)
    pa = {n: dict(prices_usd_per_1m=dict(input=prices["in"], cached=prices["cached"], output=prices["out"]), cached_in_input=True, **arms[n]) for n in arms}
    spent = pg.ledger_usd(out)
    spent_before_main = spent
    lock = threading.Lock()
    fh = open(out / (f"smoke_{a.set}.jsonl" if a.smoke_task else f"results_{a.set}{a.suffix}.jsonl"), "w", encoding="utf-8")
    smoke_arms = ["bounded", "incremental"] if a.smoke_task else (a.arms.split(",") if a.arms else ["long", "compact", "bounded", "incremental"])
    units = []  # unit = one task x all arms (random order); rounds of units, so stopping at any unit leaves arms balanced
    for rnd in range(1 if a.smoke_task else a.blocks):
        ts = list(tasks)
        rng.shuffle(ts)
        units += [(rnd, t) for t in ts]
    worst_unit = 0.0
    for b, t in units:
        s0 = pg.ledger_usd(out)
        if s0 + max(worst_unit * 1.25, 0.03) > a.stop_usd:
            print(f"stopping before round {b} task {t.name}: spent ${s0:.3f}, worst unit ${worst_unit:.3f}, stop ${a.stop_usd}"); break
        order = [(t, n) for n in smoke_arms]
        rng.shuffle(order)

        def work(item):
            t, n = item
            nonce = uuid.uuid4().hex[:12]  # unique per run: no run can read another run's cached prefix (every run is a cold session)
            arm = {**pa[n], "env": {**pa[n]["env"], "TASKRAIL_CACHE_NONCE": nonce}}
            row = run_bench.one_run(t, n, arm, b, out)
            rd = out / "runs" / f"{t.name}__{n}__{b}"
            try:
                raw = json.loads((rd / "usage.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            an = analyse(rd, t.name, store_docs)
            chk = subprocess.run([sys.executable, str(t / "check.py"), str(rd / "work")], cwd=rd / "work", capture_output=True, text=True, errors="replace")
            (rd / "check_full.txt").write_text(chk.stdout, encoding="utf-8")
            an["violations"] = re.findall(r"VIOLATION (\w+)", chk.stdout)
            row.update(block=b, calls=raw.get("calls"), usd_ledger=raw.get("usd"), cache_write=raw.get("cache_write"), analysis=an)
            with lock:
                fh.write(json.dumps(row) + "\n"); fh.flush()
                print(f"b{b} {t.name:15s} {n:16s} ok={row['success']} calls={row['calls']} ${row['usd_ledger']} {row['latency_s']}s viol={an['violations']}", flush=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
            list(ex.map(work, order))
        worst_unit = max(worst_unit, pg.ledger_usd(out) - s0)
    print(f"total spent ${pg.ledger_usd(out):.4f} of cap ${a.cap_usd} (before this stage ${spent_before_main:.4f})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
