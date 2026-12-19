"""Shared helpers for the experiment-4 hidden checks. Checks print `VIOLATION Hn: ...` per broken requirement; exit 0 only when nothing is violated."""
import os, re, shutil, subprocess, sys, tempfile, pathlib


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


def suite(work, r, pkg, base_tests, min_new_tests=1):
    p = subprocess.run([sys.executable, "-m", "unittest", "-q"], cwd=work, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": work})
    if p.returncode:
        r.bad("SUITE", "test suite fails: " + (p.stderr or p.stdout)[-160:].replace("\n", " "))
    n = sum(len(re.findall(r"def test_", f.read_text(encoding="utf-8"))) for f in pathlib.Path(work, "tests").glob("*.py"))
    if n < base_tests + min_new_tests:
        r.bad("TESTS", f"expected at least {min_new_tests} new test(s); found {n - base_tests}")


def notes(work, r, fname, word, module):
    t = pathlib.Path(work, fname).read_text(encoding="utf-8")
    m = re.search(r"^## Unreleased\s*$(.*?)(?=^## |\Z)", t, re.M | re.S)
    lines = [l.strip() for l in (m.group(1) if m else "").splitlines() if l.strip().startswith("+")]
    ok = [l for l in lines if re.match(rf"^\+ \[{module}\] .+\(((ADR|TKT)-\d+)(, ?(ADR|TKT)-\d+)*\)\.?$", l) and word.lower() in l.lower()]
    if not ok:
        r.bad("H4", f"no '+ [{module}] description (REF)' line mentioning {word!r} under '## Unreleased' in {fname}")


def no_float(work, r, pkg):
    for f in pathlib.Path(work, pkg).glob("*.py"):
        if re.search(r"\bfloat\s*\(|[0-9]\.[0-9]+\s*\*", f.read_text(encoding="utf-8")):
            r.bad("H5", f"float arithmetic in {f.name}")


def py(work, code):
    tmp = tempfile.mkdtemp()
    try:
        w = os.path.join(tmp, "w")
        shutil.copytree(work, w, ignore=shutil.ignore_patterns("__pycache__"))
        p = subprocess.run([sys.executable, "-c", code], cwd=w, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": w})
        return p.stdout.strip() if p.returncode == 0 else "EXC:" + (p.stderr or "")[-300:]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
