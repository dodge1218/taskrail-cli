"""End-to-end product demo on deterministic fixtures. Offline: no model call, no network, nothing sent.

    python examples/demo_end_to_end.py [--keep DIR]

Everything runs in a temporary TaskRail home, so your own ~/.taskrail is never read or changed. All usage figures
below are SYNTHETIC fixtures; they demonstrate the plumbing and the accounting rules, not savings.

Steps: (1) installed version, (2) Optimize on a fixture transcript, (3) a supported workflow - routine task
classification, the read-only guard and a deterministic acceptance check, (4) resource statistics from a fixture
spend ledger, (5) report preview, (6) reporting on and off, (7) deduplication of weekly then monthly reports,
(8) the community dashboard and founder report, generated locally.
"""
from __future__ import annotations

import argparse, datetime as dt, json, os, pathlib, shutil, subprocess, sys, tempfile, types

REPO = pathlib.Path(__file__).resolve().parents[1]


def sh(title, *args, env):
    print(f"\n=== {title}\n$ taskrail {' '.join(args)}")
    r = subprocess.run([sys.executable, "-m", "taskrail.cli", *args], env=env, capture_output=True, text=True)
    print((r.stdout + r.stderr).strip()[:1800])
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", help="keep the demo files in this directory")
    a = ap.parse_args()
    if a.keep:
        pathlib.Path(a.keep).mkdir(parents=True, exist_ok=True)
        return demo(pathlib.Path(a.keep), True)
    with tempfile.TemporaryDirectory(prefix="taskrail-demo-", ignore_cleanup_errors=True) as d:
        demo(pathlib.Path(d), False)


def demo(root, keep):
    home = root / "home"
    env = {**os.environ, "TASKRAIL_HOME": str(home), "TASKRAIL_IMPACT_HOME": str(home / "impact"), "PYTHONUTF8": "1"}
    os.environ.update({k: env[k] for k in ("TASKRAIL_HOME", "TASKRAIL_IMPACT_HOME")})
    sys.path.insert(0, str(REPO))
    from taskrail import community as C, impact as I, router, taskclass

    # 1. install check
    sh("1. Installed version and commands", "help", env=env)

    # 2. Optimize on a synthetic transcript: one long session that re-reads a growing context
    proj = root / "claude" / "proj-demo"; proj.mkdir(parents=True)
    t0 = dt.datetime(2026, 12, 14, tzinfo=dt.timezone.utc)
    with (proj / "s1.jsonl").open("w", encoding="utf-8") as f:
        for i in range(120):
            ctx = 20_000 + i * 1_500
            f.write(json.dumps({"type": "assistant", "sessionId": "s1", "timestamp": (t0 + dt.timedelta(minutes=i)).isoformat(),
                                "cwd": "/demo", "isSidechain": False,
                                "message": {"id": f"m{i}", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "..."}],
                                            "usage": {"input_tokens": 50, "cache_read_input_tokens": ctx - 1_550, "cache_creation_input_tokens": 1_500,
                                                      "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1_500},
                                                      "output_tokens": 400}}}) + "\n")
    sh("2. Optimize (read-only assessment of a synthetic transcript)", "optimize", "--claude-dir", str(root / "claude"),
       "--codex-dir", str(root / "none"), "--openclaw-dir", str(root / "none"), "--period", "all", "--no-cache", "--top", "3", env=env)

    # 3. A supported workflow without a model call: classify, guard, accept
    print("\n=== 3. Workflow: routine task -> cheap tier, read-only, deterministic acceptance")
    cfg = json.loads((REPO / "taskrail" / "data" / "router.example.json").read_text(encoding="utf-8"))
    ns = types.SimpleNamespace(tier=None, effort=None, max_turns=None, task_class=None, max_output_tokens=None, read_only=None)
    task = "Parse the log in build.txt and list all failing test names into the final answer."
    print("task:", task)
    print("decision:", taskclass.apply(ns, cfg, task))
    print("model for the cheap tier on the example Anthropic account:",
          next((v.get("tiers", {}).get("cheap") for v in cfg["accounts"].values() if isinstance(v, dict) and "anthropic" in str(v.get("provider", ""))), "see router.example.json"))
    work = root / "work"; work.mkdir()
    (work / "build.txt").write_text("test_a ok\ntest_b FAILED\ntest_c ok\ntest_d FAILED\n", encoding="utf-8")
    ag = router.Agent.__new__(router.Agent); ag.root = work.resolve(); ag.allow = [ag.root]; ag.read_only = True
    try:
        ag.path("build.txt", write=True)
    except PermissionError as ex:
        print("write_file refused:", ex)
    answer = "test_b\ntest_d\n"  # what a worker would return; the check below decides, not the worker
    expected = sorted(l.split()[0] for l in (work / "build.txt").read_text().splitlines() if l.endswith("FAILED"))
    print("acceptance check (deterministic):", "PASSED" if answer.split() == expected else "FAILED -> rerun once on the mid tier")

    # 4. resource statistics from a synthetic spend ledger
    ledger = root / "spend.jsonl"
    rows = [{"kind": "settle", "id": f"demo-{i}", "ts": (t0 + dt.timedelta(days=i % 7)).isoformat(), "model": "claude-haiku-5-5",
             "in": 40_000, "cached": 30_000, "out": 1_200, "usd": 0.0045, "requests": 3, "exit": 0 if i % 9 else 1} for i in range(30)]
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    sh("4a. Import a spend ledger (SYNTHETIC)", "stats", "--import-ledger", str(ledger), "--cost", env=env)
    sh("4b. Import again: idempotent, nothing doubles", "stats", "--import-ledger", str(ledger), "--cost", env=env)

    # 5. report preview: savings need a baseline; record one matched-comparison saving (SYNTHETIC)
    I.add_saving("demo-comparison-1", "2026-12-07", "2026-12-14", 12.0, 6.5, 0.5, "verified", "modeled",
                 method="matched comparison (synthetic demo)")
    sh("5. Preview a savings report (nothing is sent)", "report", env=env)

    # 6. reporting on and off
    sh("6a. Turn on weekly reporting (standing consent)", "report", "--share", "weekly", env=env)
    sh("6b. Turn it off again", "report", "--share", "private", env=env)

    # 7. deduplication on the community side
    print("\n=== 7. Deduplication: four weekly reports, then a monthly report over the same weeks")
    store = C.Store(root / "community.json")
    item = lambda rid, net, s, e: {"receipt_id": rid, "revision": 1, "period": [s, e], "baseline_usd": net + 10, "actual_usd": 10,
                                   "overhead_usd": 0, "net_usd": net, "class": "verified", "money": "modeled", "boundary": "taskrail_worker"}
    weeks = [("2026-11-02", "2026-11-09", 1000), ("2026-11-09", "2026-11-16", 1200), ("2026-11-16", "2026-11-23", 1100), ("2026-11-23", "2026-11-30", 1500)]
    base = {"schema": I.SCHEMA, "installation_id": "demo-install", "reporter_id": None, "org_id": None, "auth": "d" * 64,
            "withdrawn": [], "manual": None}
    for i, (s, e, v) in enumerate(weeks):
        store.ingest({**base, "report_id": f"wk{i}", "revision": 1, "period": [s, e], "cadence": "weekly", "items": [item(f"w{i}", v, s, e)]},
                     dt.date(2026, 12, 1))
    print("after weekly reports:", C.money(store.metrics(dt.date(2026, 12, 1))["headline_usd"]))
    store.ingest({**base, "report_id": "nov", "revision": 1, "period": ["2026-11-02", "2026-11-30"], "cadence": "monthly",
                  "items": [item(f"w{i}", v, s, e) for i, (s, e, v) in enumerate(weeks)]}, dt.date(2026, 12, 1))
    print("after the overlapping monthly report:", C.money(store.metrics(dt.date(2026, 12, 1))["headline_usd"]), "(not $9,600)")

    # 8. dashboard and founder report
    out = root / "preview"
    subprocess.run([sys.executable, "-m", "taskrail.community", "preview", "--store", str(store.path), "--outdir", str(out)], env=env)
    print("\n=== 8. Founder report (first lines)")
    print("\n".join(C.founder_report(store, dt.date(2026, 12, 1)).splitlines()[:16]))
    print(f"\nDashboard: {out / 'dashboard.html'} (local file; not published)" if keep else
          "\nThe demo files, with a local dashboard, are now removed; --keep DIR keeps them.")


if __name__ == "__main__":
    main()
