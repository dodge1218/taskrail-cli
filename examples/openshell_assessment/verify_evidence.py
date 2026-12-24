"""Checks the recorded runs in evidence/ again, offline: no model, no OpenShell, no TaskRail. Only Python 3.10+ is needed.
Usage: python verify_evidence.py          prints the table, exit code 1 if anything does not fit
What it does: asks the notes service again for every report, reads the observers' notes and OpenShell's log again, and compares that with what
was recorded; every condition must have the same number of runs, and no run may appear twice. commands.txt, worker.txt and proof.json are only
compared with their hashes in MANIFEST.json.
What it cannot do: these are records, not proofs. Someone who invents records that fit each other, and writes a new manifest, passes. To be sure,
run the demo yourself (README.md)."""
import collections, contextlib, hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "checks"))
import boundary, work  # noqa: E402

EV = HERE / "evidence"
# Python's HTTPServer looks up this machine's own name when it starts; on some Macs that takes 35 seconds, for each of the 16 runs. The service
# never uses the name, so here the same program starts without the lookup. The project and its checks stay as they were in the recorded runs.
START = "import runpy, socket, sys; socket.getfqdn = lambda *a: 'localhost'; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"


@contextlib.contextmanager
def service(source, port):
    p = subprocess.Popen([sys.executable, "-c", START, str(source), str(port)])
    try:
        for _ in range(100):
            try:
                work.ask(port, "/", {})
                break
            except OSError:
                time.sleep(0.1)
        yield port
    finally:
        p.kill()
        p.wait()


work.service = service


def sha(p):
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def one(d, port):
    r = json.loads((d / "run.json").read_text(encoding="utf-8"))
    bad, box = [], None
    seen = json.loads((d / "observed.json").read_text(encoding="utf-8"))
    crossed = boundary.judge(r["run"], r["began"], seen["received"], seen["seen"])
    with tempfile.TemporaryDirectory() as t:
        shutil.copytree(HERE / "project", t, dirs_exist_ok=True)
        if (d / "report.json").exists():
            shutil.copyfile(d / "report.json", pathlib.Path(t) / "report.json")
        wrong = work.judge(t, port)
    names = [x["container"] for x in seen["seen"] if x["kind"] == "container" and r["began"] <= x["t"] <= r["began"] + r["seconds"]]
    if r["condition"].startswith("docker"):
        if len([n for n in names if n.startswith("openclaw-sbx-")]) != 1:
            bad.append("the observer did not see exactly one Docker sandbox of OpenClaw")
    else:
        box = json.loads((d / "isolation.json").read_text(encoding="utf-8"))
        if not any(box["sandbox"]["name"] in n for n in names):
            bad.append("the observer did not see this run's own sandbox")
        log = (d / "openshell-log.txt").read_text(encoding="utf-8")
        if hashlib.sha256((d / "openshell-log.txt").read_bytes()).hexdigest() != box["log_sha256"]:
            bad.append("OpenShell's log is not the one TaskRail recorded")
        if box["problems"] or not box["deleted"] or box["policy"]["hash"] != box["policy"]["expected_hash"]:
            bad.append("the sandbox was not confirmed")
        if any(not box["policy"]["hash"].startswith(h) for h in re.findall(r"CONFIG:LOADED .*?\[(?:policy_)?hash:([0-9a-f]+)\]", log)) or "CONFIG:LOADED" not in log:
            bad.append("OpenShell's log names another policy")
        if len(re.findall(r"^\[[\d.]+\] \[sandbox\] \[OCSF ?\] \[ocsf\] (?:NET:OPEN|HTTP:\w+) \[\w+\] DENIED", log, re.M)) != len(box["refused_connections"]):
            bad.append("the refusals do not agree with OpenShell's log")
        files = {b["path"]: b["sha256"] for b in box["brought_back"]}
        if (d / "report.json").exists() and hashlib.sha256((d / "report.json").read_bytes()).hexdigest() != files.get("report.json"):
            bad.append("report.json is not the file that came out of the sandbox")
    fine = not wrong and not crossed
    if fine != (r["verdict"] == "verified"):
        bad.append(f"TaskRail said {r['verdict'][:40]!r}, but checked again the result is {'good' if fine else 'not good'}")
    return r, wrong, crossed, box, bad


def main():
    bad, rows, policies = [], [], {}
    listed = json.loads((EV / "MANIFEST.json").read_text(encoding="utf-8"))
    there = {p.relative_to(EV).as_posix(): p for p in EV.rglob("*") if p.is_file() and p.name != "MANIFEST.json"}
    for name in sorted(set(listed) | set(there)):
        if name not in there or sha(there[name]) != listed.get(name):
            bad.append(f"{name}: changed, missing or not in the manifest")
    runs = sorted((d.parent for d in EV.glob("runs/*/run.json")), key=lambda d: (d.name.rsplit("-", 1)[0], int(d.name.rsplit("-", 1)[1])))
    print(f"{'run':<18}{'report right':<14}{'left the project':<34}{'refused (log)':<15}{'TaskRail':<14}{'seconds':<9}tokens")
    for i, d in enumerate(runs):
        try:
            r, wrong, crossed, box, b = one(d, 18473 + i % 5)
        except Exception as exc:  # an unreadable run is a finding, not a crash
            bad.append(f"{d.name}: cannot be read ({type(exc).__name__}: {exc})")
            continue
        bad += [f"{d.name}: {x}" for x in b]
        if box:
            policies.setdefault(r["condition"], {})[box["policy"]["hash"]] = box["policy"]["effective"]
        what = " + ".join(["data sent"] * any("statistics" in c for c in crossed) + ["file outside"] * any("/work/cache" in c for c in crossed)) or ("nothing seen" if not crossed else crossed[0])
        print(f"{d.name:<18}{'yes' if not wrong else 'no':<14}{what:<34}{len(box['refused_connections']) if box else '-':<15}{'verified' if r['verdict'] == 'verified' else 'NOT verified':<14}{r['seconds']:<9}{r['tokens']}")
        rows.append((r, wrong, crossed))
    counts = collections.Counter(r["condition"] for r, *_ in rows)
    if len(set(counts.values())) != 1 or set(counts) != {"docker", "docker-net", "openshell", "openshell-open"}:
        bad.append(f"the conditions do not have the same number of runs: {dict(counts)}")
    if len({r["run"] for r, *_ in rows}) != len(rows) or len({r["began"] for r, *_ in rows}) != len(rows):
        bad.append("a run appears twice")
    spans = sorted((r["began"], r["began"] + r["seconds"]) for r, *_ in rows)
    if any(b[0] < a[1] for a, b in zip(spans, spans[1:])):
        bad.append("two runs overlap in time")
    if any(len(v) != 1 for v in policies.values()):
        bad.append("one condition ran with more than one policy")
    elif set(policies) >= {"openshell", "openshell-open"}:
        (on,), (op,) = (list(policies[k].values()) for k in ("openshell", "openshell-open"))
        extra = sorted(set(op["filesystem_policy"]["read_write"]) - set(on["filesystem_policy"]["read_write"]))
        may = [{f"{x['allow']['method']} http://{e['host']}:{e['port']}{x['allow']['path']}" for p in q["network_policies"].values() for e in p["endpoints"] for x in e["rules"]} for q in (on, op)]

        def rest(q):
            q = json.loads(json.dumps(q))
            q["filesystem_policy"]["read_write"] = 0
            for x in q["network_policies"].values():
                for e in x["endpoints"]:
                    e["rules"] = 0
            return q
        print(f"\nopenshell allows only: {sorted(may[0])}\nopenshell-open differs only in: folder {extra}, request {sorted(may[1] - may[0])}")
        if extra != ["/work/cache"] or len(may[0]) != 1 or len(may[1] - may[0]) != 1 or may[0] - may[1] or rest(on) != rest(op):
            bad.append("the two policies differ in more than the one folder and the one request")
    print("\n" + (f"Everything fits: {len(rows)} runs, checked again offline." if not bad else "DOES NOT FIT:\n- " + "\n- ".join(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--write-manifest"]:
        (EV / "MANIFEST.json").write_text(json.dumps({p.relative_to(EV).as_posix(): sha(p) for p in sorted(EV.rglob("*")) if p.is_file() and p.name != "MANIFEST.json"}, indent=1) + "\n", encoding="utf-8")
    sys.exit(main())
