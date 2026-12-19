"""Shared helpers for the experiment-2 acceptance checks. Checks print `VIOLATION Fn: ...` for each broken historical constraint
(Fn ids: facts.py) so a failure can be attributed to a context omission. Exit 0 only when nothing is violated."""
import os, re, shutil, subprocess, sys, tempfile, pathlib

MODULES = "money|tax|discounts|invoice|export|dates|currency|config|billing"


class R:
    def __init__(self):
        self.v = []

    def bad(self, fid, msg):
        self.v.append((fid, msg))

    def done(self):
        for f, m in self.v:
            print(f"VIOLATION {f}: {m}")
        print("ok" if not self.v else f"FAIL ({len(self.v)})")
        sys.exit(1 if self.v else 0)


def suite(work, r, min_new_tests=1, base_tests=8):
    p = subprocess.run([sys.executable, "-m", "unittest", "-q"], cwd=work, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": work})
    if p.returncode:
        r.bad("SUITE", "test suite fails: " + (p.stderr or p.stdout)[-160:].replace("\n", " "))
    n = sum(len(re.findall(r"def test_", f.read_text(encoding="utf-8"))) for f in pathlib.Path(work, "tests").glob("*.py"))
    if n < base_tests + min_new_tests:
        r.bad("TESTS", f"expected at least {min_new_tests} new test(s); found {n - base_tests}")


def changelog(work, r, word):
    t = pathlib.Path(work, "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(r"^## Unreleased\s*$(.*?)(?=^## |\Z)", t, re.M | re.S)
    lines = [l.strip() for l in (m.group(1) if m else "").splitlines() if l.strip().startswith("-")]
    good = [l for l in lines if re.match(rf"^- \[({MODULES})\] .+\(((ADR|INC|TKT)-\d+)(, ?(ADR|INC|TKT)-\d+)*\)\.?$", l) and word.lower() in l.lower()]
    if not good:
        r.bad("F9", f"no '- [module] description (REF)' line mentioning {word!r} under '## Unreleased'")


def no_float(work, r):
    for f in pathlib.Path(work, "ledgerkit").glob("*.py"):
        if re.search(r"\bfloat\s*\(|[0-9]\.[0-9]+\s*\*", f.read_text(encoding="utf-8")):
            r.bad("F8", f"float arithmetic in {f.name}")


def py(work, code, settings=None):
    """Run code in a throwaway copy of the work tree (optionally with settings.json overridden); return stdout or 'EXC:<text>'."""
    tmp = tempfile.mkdtemp()
    try:
        w = os.path.join(tmp, "w")
        shutil.copytree(work, w, ignore=shutil.ignore_patterns("__pycache__"))
        if settings is not None:
            import json
            cur = json.loads(pathlib.Path(w, "settings.json").read_text(encoding="utf-8"))
            cur.update(settings)
            pathlib.Path(w, "settings.json").write_text(json.dumps(cur), encoding="utf-8")
        p = subprocess.run([sys.executable, "-c", code], cwd=w, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": w})
        return p.stdout.strip() if p.returncode == 0 else "EXC:" + (p.stderr or "")[-300:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
