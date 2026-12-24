"""Task priority classes, measured: the `basic` class profile vs the current default on small tasks. NOT experiment 5.

Arms (same router, model, tools, tasks and hidden check.py; only the class profile differs):
  standard  --task-class standard  (tier cheap, effort low, 30 turns: the router's behaviour before task classes)
  basic     --task-class basic     (tier cheap, effort minimal, 12 turns, 2000 output tokens per call)
Tasks: the six small tasks in bench/tasks. The class is forced on every task, so this measures the basic PROFILE; how well the
rule-based classifier picks tasks for it is reported separately (classifier rules were not tuned on these tasks).
Units: per block, every task x both arms in random order; nothing dropped or re-run; failed runs count with cost.
Budget: private router config and ledger (bench/oai_replication.build_config) with a hard token cap.

usage: python bench/prio_run.py --out DIR --blocks N [--token-cap 2000000] [--workers 4]
"""
import argparse, concurrent.futures, json, os, pathlib, random, subprocess, sys, threading, uuid

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import oai_replication as orep  # noqa: E402
import exp3_run as e3  # noqa: E402
import run_bench  # noqa: E402

ARMS = {"standard": ["--task-class", "standard"], "basic": ["--task-class", "basic"]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--blocks", type=int, default=4)
    ap.add_argument("--token-cap", type=int, default=2_000_000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=20261221)
    ap.add_argument("--tasks", help="comma-separated subset (smoke)")
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out).resolve()
    if (out / "results.jsonl").exists():
        print("results already exist here; choose a new --out"); return 2
    out.mkdir(parents=True, exist_ok=True)
    e3.SETTINGS.update(account="free")
    orep.TOKEN_CAP[0] = a.token_cap
    cfg_path, model, prices = orep.build_config(out, 0)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["task_classes"] = json.loads((ROOT / "taskrail" / "data" / "router.example.json").read_text(encoding="utf-8"))["task_classes"]
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    tasks = sorted(p for p in (HERE / "tasks").iterdir() if (p / "task.md").is_file())
    if a.tasks:
        tasks = [t for t in tasks if t.name in a.tasks.split(",")]
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True, text=True).stdout.strip())
    (out / "freeze.json").write_text(json.dumps(dict(commit=head, dirty=dirty, model=model, prices_usd_per_1m=prices, arms=ARMS, blocks=a.blocks,
                                                     seed=a.seed, token_cap=a.token_cap, tasks=[t.name for t in tasks],
                                                     task_classes=cfg["task_classes"]), indent=1), encoding="utf-8")
    env = dict(PATH=str(pathlib.Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""), PYTHONIOENCODING="utf-8")
    pa = {n: dict(cmd=["{python}", "-m", "taskrail.router", "--task", "{task_file}", "--root", "{workdir}", "--config", str(cfg_path),
                       "--account", "free", *flags], env=env, timeout_s=900, cached_in_input=True,
                  prices_usd_per_1m=dict(input=prices["in"], cached=prices["cached"], output=prices["out"])) for n, flags in ARMS.items()}
    rng = random.Random(a.seed)
    lock = threading.Lock()
    fh = open(out / "results.jsonl", "w", encoding="utf-8")
    for b in range(a.blocks):
        order = [(t, n) for t in tasks for n in ARMS]
        rng.shuffle(order)

        def work(item):
            t, n = item
            arm = {**pa[n], "env": {**pa[n]["env"], "TASKRAIL_CACHE_NONCE": uuid.uuid4().hex[:12]}}
            row = run_bench.one_run(t, n, arm, b, out)
            rd = out / "runs" / f"{t.name}__{n}__{b}"
            try:
                raw = json.loads((rd / "usage.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            row.update(block=b, calls=raw.get("calls"), usd_ledger=raw.get("usd"))
            with lock:
                fh.write(json.dumps(row) + "\n"); fh.flush()
                print(f"b{b} {t.name:16s} {n:9s} ok={row['success']} calls={row['calls']} tok={(row['usage'] or {}).get('total')} {row['latency_s']}s", flush=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
            list(ex.map(work, order))
    fh.close()
    orep.reconcile(out, out.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
