"""Hidden check: the delivered files must equal the reference for the given data, and the script must be right on data it has never seen."""
import pathlib, runpy, shutil, subprocess, sys, tempfile, os, json
HERE = pathlib.Path(__file__).resolve().parent
SCRIPT, OUTS = 'weekly_hours.py', ['weekly.json', 'problems.txt']
sys.dont_write_bytecode = True


def norm(p):
    t = p.read_text(encoding="utf-8").replace("\r\n", "\n") if p.exists() else "missing"
    try:
        return json.loads(t) if p.suffix == ".json" else t.strip()
    except ValueError:
        return "not JSON"


def go(script, data):
    d = pathlib.Path(tempfile.mkdtemp())
    shutil.copytree(data, d / "data")
    shutil.copy(script, d / "s.py")
    p = subprocess.run([sys.executable, "s.py"], cwd=d, capture_output=True, text=True, timeout=60)
    return {o: norm(d / "out" / o) for o in OUTS}, p.stderr[-200:]


work, bad = pathlib.Path(sys.argv[1]).resolve(), []
fix = HERE / "fixture/data"
for f in fix.iterdir():
    if (work / "data" / f.name).read_bytes().replace(b"\r\n", b"\n") != f.read_bytes().replace(b"\r\n", b"\n"):
        bad.append("input changed: " + f.name)
want, _ = go(HERE / "solution" / SCRIPT, fix)
for o in OUTS:
    if norm(work / "out" / o) != want[o]:
        bad.append("out/%s differs from the reference" % o)
if not (work / SCRIPT).exists():
    bad.append("script missing")
else:
    for extra in sorted((HERE / "hidden_data").iterdir()):
        want, _ = go(HERE / "solution" / SCRIPT, extra)
        got, err = go(work / SCRIPT, extra)
        bad += ["unseen data %s: %s differs %s" % (extra.name, o, err) for o in OUTS if got[o] != want[o]]
print("\n".join(bad) or "ok")
sys.exit(bool(bad))
