"""Write a small, synthetic router ledger and config into a throwaway TaskRail home, then print the resource report for it.
Everything here is made up for illustration (timestamps are 'now' minus a few hours). Run:  python examples/resource_accounting/make_sample.py"""
import datetime as dt, json, os, pathlib, subprocess, sys, tempfile

with tempfile.TemporaryDirectory(prefix="taskrail-demo-home-", ignore_cleanup_errors=True) as folder:
    home = pathlib.Path(folder)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    ts = lambda h: (now - dt.timedelta(hours=h)).isoformat()
    (home / "router.json").write_text(json.dumps({"accounts": {
        "codex_plan": {"kind": "cli", "subscription": True},   # a subscription CLI lane: no per-call price
        "api_key": {"paid": True}}}), encoding="utf-8")         # a pay-per-token API key
    rows = [
        {"kind": "settle", "id": "a1", "account": "codex_plan", "model": "cli:codex", "ts": ts(5), "in": 52000, "cached": 30000, "out": 900, "usd": 0.0, "requests": 1},
        {"kind": "settle", "id": "a2", "account": "codex_plan", "model": "cli:codex", "ts": ts(3), "in": 18000, "cached": 9000, "out": 400, "usd": 0.0, "requests": 1},
        {"kind": "settle", "id": "b1", "account": "api_key", "model": "claude-haiku-5-5", "ts": ts(2), "in": 40000, "cached": 0, "out": 2500, "usd": 0.0412, "requests": 1},
    ]
    (home / "spend.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    env = {**os.environ, "TASKRAIL_HOME": str(home), "PYTHONIOENCODING": "utf-8"}
    subprocess.run([sys.executable, "-m", "taskrail.cli", "resources", "ingest"], env=env, check=True, capture_output=True)
    subprocess.run([sys.executable, "-m", "taskrail.cli", "resources", "report", "--format", "detailed"], env=env, check=True)
