"""Reproducible first run: a rail with a worker, a passing proof, a failing proof, and the approval gate. No network, no accounts, no model.

    python examples/first_run.py

Runs in a throwaway directory and exits non-zero if any step behaves differently from what the README says.
"""
import os, pathlib, secrets, subprocess, sys, tempfile

PY = sys.executable
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8",
       "TASKRAIL_SEAL_KEY": secrets.token_hex(32)}  # publishing needs a signed approval; throwaway key, a real one stays in a file (docs/TRUST_BOUNDARY.md)


def tr(cwd, *args):
    r = subprocess.run([PY, "-m", "taskrail.cli", *args], cwd=cwd, env=ENV, capture_output=True, text=True, encoding="utf-8")
    print("$ taskrail " + " ".join(a if " " not in a else repr(a) for a in args))
    out = (r.stdout + r.stderr).strip().splitlines()
    print("  " + (out[-1] if out else "(no output)") + f"   [exit {r.returncode}]")
    return r


def expect(cond, what):
    print(("  ok: " if cond else "  UNEXPECTED: ") + what)
    if not cond:
        sys.exit(1)


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
    work = pathlib.Path(d)
    tr(work, "init", "--name", "demo")
    # 1. a job whose worker does the work: the acceptance check is run by TaskRail, not reported by the worker
    tr(work, "new", "write hello.txt", "--deliverable", "hello.txt", "--check-command", "python -c \"assert open('hello.txt').read()=='hi'\"")
    tr(work, "context", "--repo", ".")
    tr(work, "run", "--adapter", "shell", "--command", "python -c \"open('hello.txt','w').write('hi')\"")
    r = tr(work, "proof", "--check-acceptance", "--strict")
    expect(r.returncode == 0, "the check passed, so the proof packet was written")
    r = tr(work, "gate", "publish")
    expect(r.returncode != 0, "publishing is blocked until a human approves")
    tr(work, "approve", "--by", "you")
    r = tr(work, "gate", "publish")
    expect(r.returncode == 0, "after a signed approval of the declared file the gate passes")
    # 2. a job whose worker claims success but does nothing: the check fails and --strict says so
    tr(work, "new", "write goodbye.txt", "--check-command", "python -c \"assert open('goodbye.txt').read()=='bye'\"")
    tr(work, "context", "--repo", ".")
    tr(work, "run", "--adapter", "shell", "--command", "python -c \"print('done, everything works')\"")
    r = tr(work, "proof", "--check-acceptance", "--strict")
    expect(r.returncode != 0, "the worker said 'done' but the check failed: not accepted")
print("first run reproduced.")
