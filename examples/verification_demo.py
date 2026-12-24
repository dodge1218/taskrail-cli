"""Verification demo: "your agent says the work is done; TaskRail checks". Synthetic, zero cost, no network, no model.

    python examples/verification_demo.py

Part A. A worker runs a 20-case numerical job. Its reporting script prints "REPORT OK" and exits 0, but 3 cases
        silently produced no usable data. TaskRail recomputes from the raw outputs, finds the gap, and hands back
        actionable evidence. Corrected work is then verified, approved, and a later edit invalidates the approval.
Part B. Stale CI evidence: a green run exists, but for an older commit.

Illustrative of a class of failure (a success exit code on incomplete data); the data here are synthetic. Exits non-zero
if any step behaves differently from what the README says.
"""
import json, os, pathlib, secrets, subprocess, sys, tempfile

PY = sys.executable
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8",
       "TASKRAIL_SEAL_KEY": secrets.token_hex(32),  # publishing needs a signed approval; throwaway key, a real one stays in a file (docs/TRUST_BOUNDARY.md)
       "PYTHONPATH": os.pathsep.join(filter(None, [str(__import__("pathlib").Path(__file__).resolve().parent.parent), os.environ.get("PYTHONPATH")]))}  # works from a plain checkout
N = 20

SIM = '''
import csv, json, pathlib, sys
bad = {3, 11, 17} if "--buggy" in sys.argv else set()
out = pathlib.Path("out"); out.mkdir(exist_ok=True)
rows = []
for i in range(1, %d + 1):
    if i in bad:
        if i == 11: continue                      # silently skipped
        (out / f"case_{i:02d}.json").write_text(json.dumps({"case": i, "energy": "nan"}))   # silently NaN
        continue
    v = round(-1.0 - 0.05 * i, 6)
    (out / f"case_{i:02d}.json").write_text(json.dumps({"case": i, "energy": v}))
    rows.append({"case": i, "energy": v})
with open("results.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=["case", "energy"]); w.writeheader(); w.writerows(rows)
mean = sum(r["energy"] for r in rows) / len(rows)
json.dump({"mean_energy": round(mean, 6), "cases": len(rows)}, open("summary.json", "w"))
print("REPORT OK: mean energy", round(mean, 6))   # exits 0 either way
''' % N


def tr(cwd, *args, quiet=False):
    r = subprocess.run([PY, "-m", "taskrail.cli", *args], cwd=cwd, env=ENV, capture_output=True, text=True, encoding="utf-8")
    if not quiet:
        print("$ taskrail " + " ".join(a if " " not in a and "{" not in a else repr(a) for a in args))
        for line in (r.stdout + r.stderr).strip().splitlines()[-4:]:
            print("  " + line)
        print(f"  [exit {r.returncode}]")
    return r


def expect(cond, what):
    print(("  ok: " if cond else "  UNEXPECTED: ") + what)
    if not cond:
        sys.exit(1)


def part_a(work):
    print("== Part A: incomplete numerical data behind a success exit code ==")
    (work / "sim.py").write_text(SIM)
    tr(work, "init", "--name", "demo", quiet=True)
    complete = json.dumps({"dir": "out", "pattern": "case_*.json", "expected": N})
    recompute = json.dumps({"raw": "results.csv", "column": "energy", "stat": "mean", "reported": "summary.json", "reported_key": "mean_energy", "expected_rows": N})
    tr(work, "new", f"run {N} cases and report the mean energy", "--deliverable", "summary.json", "--deliverable", "results.csv",
       "--check", f"profile:outputs_complete:{complete}", "--check", f"profile:numeric_recompute:{recompute}", quiet=True)
    tr(work, "context", "--repo", ".", quiet=True)
    r = tr(work, "run", "--adapter", "shell", "--command", f'"{PY}" sim.py --buggy')
    expect(r.returncode == 0, "the worker finished and its reporting script returned success (exit 0)")
    r = tr(work, "verify")
    expect(r.returncode == 1 and "failed" in r.stdout, "TaskRail's verification FAILED despite the success exit code")
    expect("missing" in r.stdout or "NaN" in r.stdout or "20" in r.stdout, "the reason names the incomplete data")
    tr(work, "proof", "--check-acceptance", quiet=True)   # evidence packet written; this alone is not verification
    r = tr(work, "approve", "--by", "you")
    expect(r.returncode != 0, "a proof packet exists, but approval is refused because verification failed")
    # corrected work
    r = tr(work, "run", "--adapter", "shell", "--command", f'"{PY}" sim.py')
    r = tr(work, "proof", "--check-acceptance", "--strict")
    expect(r.returncode == 0, "corrected work is independently verified")
    r = tr(work, "approve", "--by", "you")
    expect(r.returncode == 0, "a verified result can be approved")
    r = tr(work, "gate", "publish")
    expect(r.returncode == 0, "the gate passes while the evidence is unchanged")
    s = json.loads((work / "summary.json").read_text()); s["mean_energy"] = -9.9
    (work / "summary.json").write_text(json.dumps(s))
    r = tr(work, "gate", "publish")
    expect(r.returncode != 0 and "no longer covers" in (r.stdout + r.stderr), "editing a deliverable after approval invalidates the approval")
    r = tr(work, "verify", "status")
    expect(r.returncode == 2, "and verification is now stale (inconclusive), not silently still 'verified'")


def part_b(work):
    print("\n== Part B: stale CI evidence ==")
    old, new = "a" * 40, "b" * 40
    (work / "runs.json").write_text(json.dumps([{"headSha": old, "conclusion": "success", "status": "completed", "jobs": [{"conclusion": "success"}] * 8}]))
    args = json.dumps({"sha": new, "runs_json": "runs.json", "expect_jobs": 8})
    tr(work, "new", "release commit " + new[:7], "--check", f"profile:ci_commit:{args}", quiet=True)
    r = tr(work, "verify")
    expect(r.returncode == 1 and "stale" in r.stdout, "a green run for an OLDER commit is not accepted for the new one")
    (work / "runs.json").write_text(json.dumps([{"headSha": new, "conclusion": "success", "status": "completed", "jobs": [{"conclusion": "success"}] * 8}]))
    r = tr(work, "verify")
    expect(r.returncode == 0, "the run for exactly the right commit verifies")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    a = pathlib.Path(d) / "a"; a.mkdir()
    part_a(a)
    b = pathlib.Path(d) / "b"; b.mkdir()
    tr(b, "init", "--name", "ci", quiet=True)
    part_b(b)
print("\nverification demo reproduced.")
