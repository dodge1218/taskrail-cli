"""Run the test suite one module per process and record a machine-readable result (stdlib only).

    python scripts/run_suite.py --out results.json                 # every tests/test_*.py, one at a time
    python scripts/run_suite.py --modules test_cli test_bench --limit 1500
    python scripts/run_suite.py --tree ../other-checkout --out pre.json   # same run against another checkout
    python scripts/run_suite.py --compare pre.json cur.json        # side-by-side table, exit 1 if cur is worse

Each module runs in its own interpreter, sequentially, so a slow or hung module cannot hide the others and two modules never
compete for ports or CPU. A module that exceeds --limit is stopped together with everything it started (taskrail.shell.run_tree
reaps the whole tree), so a timed-out run leaves no stray processes. The record keeps exit code, wall time, test counts and the
last lines of output; it also records the load the machine was under (1-minute average where the platform has one, otherwise
the number of python processes) so a slow result can be told apart from a changed one.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT_LIMIT = 1500.0
COUNT = re.compile(r"^Ran (\d+) tests? in ([0-9.]+)s", re.M)
RESULT = re.compile(r"^(OK|FAILED)(?: \(([^)]*)\))?", re.M)


def python_processes() -> int | None:
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq python.exe", "/NH"], capture_output=True, text=True, timeout=20).stdout
            return sum(1 for line in out.splitlines() if line.lower().startswith("python.exe"))
        found = subprocess.run(["pgrep", "-i", "python"], capture_output=True, text=True, timeout=20)
        return len(found.stdout.split()) if found.returncode in (0, 1) else None  # 1: none
    except (OSError, subprocess.SubprocessError):
        return None


def load() -> dict:
    out: dict = {"python_processes": python_processes()}
    if hasattr(os, "getloadavg"):
        out["loadavg_1m"] = round(os.getloadavg()[0], 2)
    return out


def run_module(tree: pathlib.Path, module: str, limit: float) -> dict:
    sys.path.insert(0, str(tree))
    from taskrail.shell import run_tree  # the tree under test supplies the lifecycle-enforcing runner
    rec: dict = {"module": module, "limit_s": limit, "load_before": load()}
    t0 = time.monotonic()
    try:
        done = run_tree([sys.executable, "-u", "-m", "unittest", f"tests.{module}"], cwd=str(tree), timeout=limit)
        rec["exit"], text = done.returncode, (done.stdout or "") + (done.stderr or "")
    except subprocess.TimeoutExpired as exc:
        rec["exit"], rec["timed_out"] = 124, True
        text = (exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else exc.stdout or "") + (
            exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else exc.stderr or "")
    rec["wall_s"] = round(time.monotonic() - t0, 1)
    m = COUNT.search(text)
    rec["tests"], rec["tests_s"] = (int(m.group(1)), float(m.group(2))) if m else (None, None)
    r = RESULT.search(text)
    rec["result"] = (r.group(1) + (f" ({r.group(2)})" if r.group(2) else "")) if r else ("TIMEOUT" if rec.get("timed_out") else "NO RESULT")
    rec["failed"] = sorted(set(re.findall(r"^(?:FAIL|ERROR): (\S+)", text, re.M)))
    rec["tail"] = text.strip().splitlines()[-4:]
    return rec


def compare(a_path: str, b_path: str) -> int:
    a = {r["module"]: r for r in json.loads(pathlib.Path(a_path).read_text(encoding="utf-8"))["modules"]}
    b = {r["module"]: r for r in json.loads(pathlib.Path(b_path).read_text(encoding="utf-8"))["modules"]}
    worse = 0
    print(f"{'module':28} {'A':>16} {'B':>16}")
    for name in sorted(set(a) | set(b)):
        def cell(r):
            return "absent" if r is None else f"{r['result'].split()[0]} {r['wall_s']:.0f}s"
        ra, rb = a.get(name), b.get(name)
        flag = ""
        if rb is not None and not rb["result"].startswith("OK") and (ra is None or ra["result"].startswith("OK")):
            flag, worse = "  <-- regression", worse + 1
        print(f"{name:28} {cell(ra):>16} {cell(rb):>16}{flag}")
    return 1 if worse else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tree", default=str(HERE.parent), help="checkout to test (default: this one)")
    ap.add_argument("--modules", nargs="*", help="module names without .py (default: every tests/test_*.py)")
    ap.add_argument("--limit", type=float, default=DEFAULT_LIMIT, help="seconds per module before its whole process tree is stopped")
    ap.add_argument("--out", help="write the JSON record here")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"))
    a = ap.parse_args(argv)
    if a.compare:
        return compare(*a.compare)
    tree = pathlib.Path(a.tree).resolve()
    modules = a.modules or sorted(p.stem for p in (tree / "tests").glob("test_*.py"))
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=tree, capture_output=True, text=True).stdout.strip()
    record = {"tree": str(tree), "head": head, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "python": sys.version.split()[0], "modules": []}
    for m in modules:
        rec = run_module(tree, m, a.limit)
        record["modules"].append(rec)
        print(f"{m:28} {rec['result']:28} {rec['wall_s']:>7.1f}s  exit={rec['exit']}  (load {rec['load_before']})", flush=True)
        if a.out:
            pathlib.Path(a.out).write_text(json.dumps(record, indent=1), encoding="utf-8")
    bad = [r["module"] for r in record["modules"] if not r["result"].startswith("OK")]
    print(f"\n{len(modules) - len(bad)}/{len(modules)} modules OK" + (f"; not OK: {', '.join(bad)}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
