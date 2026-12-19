"""Acceptance check: run as `python check.py WORKDIR`. Exit 0 = done. Kept OUTSIDE the fixture."""
import hashlib, json, os, shutil, subprocess, sys
work = os.path.abspath(sys.argv[1]); here = os.path.dirname(os.path.abspath(__file__))
def fail(m):
    print("FAIL:", m); sys.exit(1)
def h(p): return hashlib.sha256(open(p, "rb").read().replace(b"\r\n", b"\n")).hexdigest()
try:
    for s in ("stage1.py", "stage2.py", "stage4.py"):
        if h(os.path.join(work, s)) != h(os.path.join(here, "fixture", s)): fail(f"{s} was changed")
    shutil.rmtree(os.path.join(work, "out"), ignore_errors=True)
    for s in range(1, 5):
        p = subprocess.run([sys.executable, f"stage{s}.py"], cwd=work, capture_output=True, text=True)
        if p.returncode: fail(f"stage{s} fails from a clean start: {p.stderr[-200:]}")
    if json.load(open(os.path.join(work, "out", "final.json"))) != {"total": 385, "ok": True}: fail("final.json wrong")
except SystemExit: raise
except Exception as e: fail(repr(e))
print("ok")
