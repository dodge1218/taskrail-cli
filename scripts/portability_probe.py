"""Portability probe: the behaviours that differ between operating systems, run against an installed TaskRail. Standard library only.

  python scripts/portability_probe.py [--json out.json]

Each check prints PASS / FAIL / SKIP with evidence. It never touches ~/.taskrail (everything runs in a temp TASKRAIL_HOME), never
calls a model, and is light enough to run on a busy machine (a few short processes, no busy loops).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PY = sys.executable
results = []


def check(name, ok, evidence="", skip=False):
    status = "SKIP" if skip else "PASS" if ok else "FAIL"
    results.append({"check": name, "status": status, "evidence": str(evidence)[:300]})
    print(f"{status} {name}" + (f"  [{str(evidence)[:150]}]" if evidence else ""))


WRITER = ("import sys; from taskrail.ledgerio import append_line\n"
          "p, tag, n = sys.argv[1], sys.argv[2], int(sys.argv[3])\n"
          "for i in range(n):\n"
          "    append_line(p, '{\"w\": \"%s\", \"i\": %d, \"pad\": \"%s\"}' % (tag, i, 'x' * 300))\n")


def concurrent_writers(tmp):
    from taskrail.ledgerio import read_ledger
    path = str(tmp / "conc.jsonl")
    procs = [subprocess.Popen([PY, "-c", WRITER, path, f"w{k}", "120"]) for k in range(6)]
    codes = [p.wait(120) for p in procs]
    rows, bad = read_ledger(path, record=False)
    keys = {(r["w"], r["i"]) for r in rows}
    check("6 concurrent processes x 120 appends: every row present exactly once, none torn", codes == [0] * 6 and len(rows) == 720 and len(keys) == 720 and not bad, f"rows={len(rows)} unique={len(keys)} bad={len(bad)} exit={codes}")


def interrupted_writer(tmp):
    from taskrail.ledgerio import read_ledger
    path = str(tmp / "kill.jsonl")
    p = subprocess.Popen([PY, "-c", WRITER, path, "k", "2000000"])
    time.sleep(0.6)
    p.kill()  # SIGKILL on POSIX, TerminateProcess on Windows: no cleanup runs
    p.wait(30)
    try:
        rows, bad = read_ledger(path, record=False)
        # a kill may leave one torn final line; it must be reported, never silently merged or lost
        ok = len(rows) > 0 and all("w" in r for r in rows) and len(bad) <= 1
        check("writer killed mid-append: ledger still readable; at most one torn line, reported not hidden", ok, f"rows={len(rows)} torn={len(bad)}")
        again = subprocess.run([PY, "-c", WRITER, path, "after", "5"], capture_output=True, text=True)
        rows2, _ = read_ledger(path, record=False)
        check("appending after the interruption works and the new rows are readable", again.returncode == 0 and sum(1 for r in rows2 if r["w"] == "after") == 5, again.stderr[-120:])
    except Exception as e:  # noqa: BLE001 - a crash here IS the finding
        check("writer killed mid-append: ledger still readable", False, repr(e))


def timeout_kills_tree(tmp):
    """The lane-reliability defect: subprocess.run(timeout) kills only the direct child; a grandchild keeps the pipes open and the caller hangs."""
    code = ("import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
            "time.sleep(600)\n")
    cfg = {"accounts": {"slow": {"kind": "cli", "cmd": [PY, "-c", code], "timeout_s": 4, "subscription": True}}}
    driver = ("import json, sys, pathlib, time\n"
              "from taskrail import routing\n"
              "cfg = json.loads(sys.argv[1]); t = time.time()\n"
              "try:\n"
              "    routing.run_cli(cfg, 'slow', 'x', pathlib.Path('.'), pathlib.Path(sys.argv[2]), 'probe', pathlib.Path(sys.argv[3]))\n"
              "except BaseException as e:\n"
              "    print('raised', type(e).__name__)\n"
              "print('elapsed', round(time.time() - t, 1))\n")
    t0 = time.time()
    try:
        r = subprocess.run([PY, "-c", driver, json.dumps(cfg), str(tmp / "t.jsonl"), str(tmp)], capture_output=True, text=True, timeout=45, cwd=tmp)
        el = time.time() - t0
        check("CLI lane with a 4 s timeout and a grandchild process returns promptly (process tree killed)", el < 30, f"returned in {el:.1f}s; {r.stdout.strip()[:100]}")
    except subprocess.TimeoutExpired:
        check("CLI lane with a 4 s timeout and a grandchild process returns promptly (process tree killed)", False, "still blocked after 45 s: grandchild kept the pipes open")


def unicode_and_space_home(tmp):
    home = tmp / "h\u00e9llo wor\u00fcld dir"
    home.mkdir()
    (home / "spend.jsonl").write_text(json.dumps({"kind": "settle", "id": "a", "account": "x", "model": "m", "ts": "2026-12-19T00:00:00+00:00", "in": 10, "out": 1, "usd": 0.0}) + "\n", encoding="utf-8")
    env = {**os.environ, "TASKRAIL_HOME": str(home), "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([PY, "-m", "taskrail.cli", "resources", "ingest"], env=env, capture_output=True, text=True, encoding="utf-8")
    r2 = subprocess.run([PY, "-m", "taskrail.cli", "resources", "report", "--format", "json"], env=env, capture_output=True, text=True, encoding="utf-8")
    ok = r.returncode == 0 and r2.returncode == 0 and '"n"' in r2.stdout or "11" in r2.stdout
    check("home path with spaces and non-ASCII characters: ingest and weekly report work", r.returncode == 0 and r2.returncode == 0 and ok, (r.stderr or r2.stderr)[-150:])


def read_only_home(tmp):
    if os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0):
        check("read-only home directory fails cleanly (no traceback)", True, "not applicable on Windows or as root", skip=True)
        return
    home = tmp / "ro"
    home.mkdir()
    os.chmod(home, 0o500)
    try:
        env = {**os.environ, "TASKRAIL_HOME": str(home)}
        r = subprocess.run([PY, "-m", "taskrail.cli", "resources", "observe", "--account", "a", "--used-pct", "5", "--resets-at", "2026-12-25T00:00:00Z"], env=env, capture_output=True, text=True)
        check("read-only home directory fails cleanly (non-zero exit, no Python traceback)", r.returncode != 0 and "Traceback" not in r.stderr, (r.stderr or r.stdout)[-160:])
    finally:
        os.chmod(home, 0o700)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    import taskrail
    print(f"# {platform.platform()} | python {platform.python_version()} | taskrail from {Path(taskrail.__file__).parent}")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        tmp = Path(d)
        for fn in (concurrent_writers, interrupted_writer, timeout_kills_tree, unicode_and_space_home, read_only_home):
            try:
                fn(tmp)
            except Exception as e:  # noqa: BLE001
                check(fn.__name__, False, repr(e))
    if a.json:
        Path(a.json).write_text(json.dumps({"platform": platform.platform(), "python": platform.python_version(), "results": results}, indent=1), encoding="utf-8")
    return 0 if all(r["status"] != "FAIL" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
