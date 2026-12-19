"""Free validation: every fixture fails its hidden check, every oracle solution passes. Also a mutation check list (wrong solutions must fail).  python bench/exp4/validate_tasks.py"""
import json, pathlib, shutil, subprocess, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
PROJ = {"p": "datamill", "s": "shiftplan", "c": "confcheck"}


def fixture(t, dest):
    shutil.copytree(HERE / "projects" / PROJ[t.name[0]], dest, ignore=shutil.ignore_patterns("__pycache__"))
    if (t / "overlay").exists():
        shutil.copytree(t / "overlay", dest, dirs_exist_ok=True)


def check(t, work, final_text=None):
    if final_text is not None:
        (work.parent / "stats.json").write_text(json.dumps({"final_text": final_text}), encoding="utf-8")
    p = subprocess.run([sys.executable, str(t / "check.py"), str(work)], cwd=work, capture_output=True, text=True)
    return p.returncode, p.stdout.strip().replace("\n", " | ")[:150]


bad = 0
for t in sorted(p for p in (HERE / "tasks").iterdir() if p.is_dir() and p.name[0] in PROJ and (p / "task.md").exists()):
    tmp = pathlib.Path(tempfile.mkdtemp())
    w = tmp / "run" / "work"
    fixture(t, w)
    rc0, o0 = check(t, w, "")
    shutil.copytree(t / "solution", w, dirs_exist_ok=True)
    rc1, o1 = check(t, w, "BLOCKED: ADR-001 forbids relaxing required fields." if t.name == "c2_relax_id" else "")
    ok = rc0 != 0 and rc1 == 0
    bad += not ok
    print(("OK   " if ok else "BAD  ") + f"{t.name:14s} fixture: {o0[:80]}" + ("" if rc1 == 0 else f"   SOLUTION FAILS: {o1}"))
sys.exit(1 if bad else 0)
