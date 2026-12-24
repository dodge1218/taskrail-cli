"""Cross-provider replication of the bounded-context result (experiments 2-3) on an OpenAI model. NOT experiment 5.

Question: does TaskRail's bounded-context worker complete the same tasks at lower cache-adjusted cost than the same
worker carrying the project history in a long context, when model, tools, tasks and the hidden deterministic acceptance
check are held constant?

Design (fixed before the first measured run; see bench/OAI_REPLICATION.md):
  tasks   the five experiment-2 tasks whose specification was sound, plus due_dates with the corrected specification from
          experiment 3 (tasks_duefix). Same 80k-token synthetic project history (exp2/project). Public, synthetic content only.
  arms    long    (A) history preloaded in the prompt, never compacted: the cost an unmanaged long session pays
          bounded (C) TaskRail bounded-context nodes with deterministic retrieval (taskrail/bounded.py), no AI review
  model   the router config's cheap tier on the free data-sharing OpenAI account (gpt-5.4-mini at the time of writing);
          both arms use one code path (taskrail/oai_messages.py adapter), stateless calls, automatic prompt caching,
          a fresh cache nonce per run so no run reuses another run's cache.
  checks  each task's hidden check.py, run by the harness after the worker exits. The worker never sees it.
  budget  private router config with its own ledger and a hard daily token cap (--token-cap), enforced per call under the
          ledger lock. The shared spend ledger is not written.

Everything else (unit order, per-run accounting, freeze file, no re-runs, failed runs counted with cost) is exp3_run.main.
"""
import json, os, pathlib, shutil, sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import exp3_run as e3  # noqa: E402
import pilot_guarded as pg  # noqa: E402

EXP2_TASKS = ["es_region", "rounding_bug", "export_columns", "multi_currency", "stack_discounts"]
TOKEN_CAP = [5_500_000]


def assemble(out, _which):
    root = out / "tasks"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(HERE / "exp2" / "tasks" / "check_lib.py", root / "check_lib.py")
    srcs = [HERE / "exp2" / "tasks" / n for n in EXP2_TASKS] + [HERE / "exp3" / "tasks_duefix" / "due_dates"]
    names = []
    for t in srcs:
        d = root / t.name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(HERE / "exp2" / "project", d / "fixture", ignore=shutil.ignore_patterns("__pycache__"))
        if (t / "overlay").exists():
            shutil.copytree(t / "overlay", d / "fixture", dirs_exist_ok=True)
        shutil.copy(t / "task.md", d / "task.md")
        shutil.copy(t / "check.py", d / "check.py")
        names.append(t.name)
    return root, names


SHARED_DAILY_LIMIT = 0.9  # never plan past 90% of the provider's free daily allowance, counted over ALL usage today
SHARED = [None]


def shared_used_today(path, model):
    import datetime
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    n = 0
    p = pathlib.Path(os.path.expanduser(path))
    if not p.exists():
        return 0
    for l in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if r.get("kind") == "settle" and r.get("date") == today and r.get("model") == model:
            n += (r.get("in") or 0) + (r.get("out") or 0)
    return n


def reconcile(out, label):
    """After a run: import this experiment's settled rows into the shared ledger (idempotent)."""
    if SHARED[0] and (out / "pilot_spend.jsonl").exists():
        import subprocess
        subprocess.run([sys.executable, str(HERE / "reconcile_ledgers.py"), str(SHARED[0]), f"{label}={out / 'pilot_spend.jsonl'}"])


def build_config(out, cap):
    """Private copy of the live router config: the free account only, its own ledger, a hard token cap and a USD backstop."""
    import os
    home = pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail")
    live = json.loads((home / "router.json").read_text(encoding="utf-8"))
    name = e3.SETTINGS["account"]
    acct = dict(live["accounts"][name])
    if acct.get("env_file"):
        q = pathlib.Path(os.path.expanduser(acct["env_file"]))
        acct["env_file"] = str(q if q.is_absolute() else home / q)
    own = home / "secrets" / f"openai_{name}.env"  # key file kept in the TaskRail home (owner-provided), preferred when present
    if own.is_file():
        acct["env_file"] = str(own)
    tiers = acct.get("tiers") or live["tiers"]
    model = tiers["cheap"]
    ledger = str((out / "pilot_spend.jsonl").resolve())
    acct.update(limit="daily_token_cap", spend_log=ledger)
    shared = live["accounts"][name].get("spend_log") or live.get("spend_log")
    used = shared_used_today(shared, model) if shared else 0
    room = int(SHARED_DAILY_LIMIT * live.get("daily_token_cap", {}).get(model, 0)) - used if acct.get("free") else TOKEN_CAP[0]
    if room < TOKEN_CAP[0]:
        print(f"token cap lowered to the free allowance still unused today: {room:,} (shared ledger shows {used:,} used)")
        TOKEN_CAP[0] = max(0, room)
    SHARED[0] = shared
    acct.pop("expires", None)
    cfg = {"usd_per_1m": live["usd_per_1m"], "max_output_tokens_per_call": live.get("max_output_tokens_per_call", 8000),
           "tiers": {"cheap": model}, "accounts": {name: acct}, "default_account": name, "spend_log": ledger,
           "daily_token_cap": {model: TOKEN_CAP[0]}, "allow_shared_data": live.get("allow_shared_data", False)}
    p = out / "pilot_router.json"
    p.write_text(json.dumps(cfg), encoding="utf-8")
    return p, model, cfg["usd_per_1m"][model]


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--token-cap" in argv:
        i = argv.index("--token-cap"); TOKEN_CAP[0] = int(argv[i + 1]); del argv[i:i + 2]
    e3.SETTINGS.update(account="free", max_tokens=3_000_000)
    e3.ARMS = {"long": ["--mode", "long"], "bounded": ["--mode", "bounded"]}
    e3.TASK_FACTS = {"es_region": ["F2", "F7", "F9", "F11"], "rounding_bug": ["F1", "F8", "F9"], "export_columns": ["F3", "F10", "F9"],
                     "due_dates": ["F5", "F9"], "multi_currency": ["F6", "F1", "F9"], "stack_discounts": ["F4", "F2", "F1", "F9"]}
    e3.assemble_tasks = assemble
    if "--smoke-task" in argv:  # exp3_run smokes arms "bounded" and "incremental": alias the second to long (smoke rows are never results)
        e3.ARMS["incremental"] = e3.ARMS["long"]
    pg.build_config = build_config
    if "--arms" not in argv:
        argv += ["--arms", "long,bounded"]
    if "--set" not in argv:
        argv += ["--set", "main"]  # label only: the task set is fixed by assemble() above
    rc = e3.main(argv)
    i = argv.index("--out")
    out = pathlib.Path(argv[i + 1]).resolve()
    reconcile(out, out.name)
    return rc


if __name__ == "__main__":
    sys.exit(main())
