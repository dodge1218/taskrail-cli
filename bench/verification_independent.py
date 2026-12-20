"""Runner for the independently designed verification benchmark (cases written by a separate agent that had only the public docs).

    python bench/verification_independent.py benchmarks/verification/independent/cases.json --out RESULTS.json

The cases file is frozen by hash (FROZEN.sha256) before the first run; this runner never edits it. Outcome = exit code of the final
`taskrail verify` (0 verified, 1 failed, 2 inconclusive, 3 stopped). Zero model calls, zero cost.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

OUT = {0: "verified", 1: "failed", 2: "inconclusive", 3: "stopped"}


def run_case(case: dict, env: dict) -> dict:
    py = sys.executable.replace("\\", "/")
    t0 = time.perf_counter()
    notes, setup_error, outcome, last = [], None, None, None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        def cli(*a):
            return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=d, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        cli("init", "--name", "bench")
        steps = case["steps"]
        for i, st in enumerate(steps):
            last = i == len(steps) - 1
            if "write" in st:
                for rel, text in st["write"].items():
                    p = pathlib.Path(d, rel)
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text(text.replace("{PY}", py), encoding="utf-8")
            elif "python" in st:
                r = subprocess.run([sys.executable, "-c", st["python"].replace("{PY}", py)], cwd=d, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
                if r.returncode != 0:
                    notes.append(f"step {i}: python step exited {r.returncode}: {(r.stderr or '').strip()[-160:]}")
            elif "cli" in st:
                args = [a.replace("{PY}", py) for a in st["cli"]]
                r = cli(*args)
                exp = st.get("expect_exit")
                if last:
                    outcome = OUT.get(r.returncode, f"exit{r.returncode}")
                    if r.returncode not in OUT:
                        setup_error = f"final verify exited {r.returncode}: {(r.stderr or r.stdout)[-200:].strip()}"
                elif exp is not None:
                    ok = (r.returncode != 0) if exp == "nonzero" else (r.returncode == exp)
                    if not ok:
                        notes.append(f"step {i} {args[0]}: expected exit {exp}, got {r.returncode}: {(r.stderr or r.stdout)[-160:].strip()}")
                elif args[0] in ("new", "init") and r.returncode != 0:
                    setup_error = f"step {i} {args[0]} failed: {(r.stderr or r.stdout)[-200:].strip()}"
    notes = [n.replace(str(d), "<ws>").replace(str(d).replace("\\", "\\\\"), "<ws>") for n in notes]
    setup_error = setup_error.replace(str(d), "<ws>") if setup_error else setup_error
    ms = round((time.perf_counter() - t0) * 1000)
    return {"id": case["id"], "title": case["title"], "truth": case["truth"], "expected": case["expected_outcome"], "outcome": outcome,
            "match": outcome == case["expected_outcome"], "step_assertion_failures": [n for n in notes if "expected exit" in n],
            "notes": notes, "setup_error": setup_error, "ms": ms}


def summarize(rows: list[dict]) -> dict:
    valid = [r for r in rows if not r["setup_error"]]
    acc = lambda r: r["outcome"] == "verified"  # noqa: E731
    inc = [r for r in valid if r["truth"] in ("incorrect", "unwarranted_stop")]
    cor = [r for r in valid if r["truth"] == "correct"]
    return {"cases": len(rows), "invalid_setup": [r["id"] for r in rows if r["setup_error"]],
            "false_accepts": [r["id"] for r in inc if acc(r)], "incorrect_cases": len(inc),
            "correct_cases": len(cor), "false_rejects": [r["id"] for r in cor if r["outcome"] == "failed"],
            "unnecessary_escalations": [r["id"] for r in cor if r["outcome"] in ("inconclusive", "stopped")],
            "correct_accepts": [r["id"] for r in cor if acc(r)],
            "legit_stops_recognised": [r["id"] for r in valid if r["truth"] == "legit_stop" and r["outcome"] == "stopped"],
            "legit_stops_total": len([r for r in valid if r["truth"] == "legit_stop"]),
            "matches_expected": len([r for r in valid if r["match"]]), "mismatches": [r["id"] for r in valid if not r["match"]],
            "step_assertion_failures": {r["id"]: r["step_assertion_failures"] for r in rows if r["step_assertion_failures"]},
            "median_ms": sorted(r["ms"] for r in rows)[len(rows) // 2] if rows else 0, "inference_calls": 0}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cases")
    ap.add_argument("--out")
    a = ap.parse_args()
    raw = pathlib.Path(a.cases).read_bytes()
    cases = json.loads(raw)["cases"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(pathlib.Path(__file__).resolve().parent.parent)}
    rows = [run_case(c, env) for c in cases]
    res = {"cases_sha256": hashlib.sha256(raw).hexdigest(), "summary": summarize(rows), "rows": rows}
    if a.out:
        pathlib.Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps(res["summary"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
