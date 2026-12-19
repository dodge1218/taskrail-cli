#!/usr/bin/env python3
"""Free validation (no model): every task's fixture (project + overlay) must FAIL its check, and fixture + oracle solution must PASS."""
import pathlib, shutil, subprocess, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
bad = 0
for t in sorted(p for p in (HERE / "tasks").iterdir() if p.is_dir()):
    res = []
    for variant in ("fixture", "solution"):
        w = pathlib.Path(tempfile.mkdtemp()) / "w"
        shutil.copytree(HERE.parent / "exp2" / "project", w, ignore=shutil.ignore_patterns("__pycache__", "history"))
        for sub in ("overlay",) + (("solution",) if variant == "solution" else ()):
            if (t / sub).exists():
                shutil.copytree(t / sub, w, dirs_exist_ok=True)
        p = subprocess.run([sys.executable, str(t / "check.py"), str(w)], cwd=w, capture_output=True, text=True)
        res.append((variant, p.returncode, p.stdout.strip().replace("\n", " | ")[:150]))
        shutil.rmtree(w.parent, ignore_errors=True)
    ok = res[0][1] != 0 and res[1][1] == 0
    bad += not ok
    print(("OK  " if ok else "BAD ") + t.name, "| fixture:", res[0][1], res[0][2][:90], "| solution:", res[1][1], res[1][2][:90])
sys.exit(1 if bad else 0)
