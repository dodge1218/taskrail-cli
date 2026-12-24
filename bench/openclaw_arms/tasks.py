"""The 12 tasks: six kinds, one for tuning and one held out each. Mostly fixtures and hidden checks that already exist in this repository.

build(task, dest)      -> dest/proj (project), dest/checks (visible check, runs inside the sandbox)
solution(task, dest)   -> files to copy over the project (reference solution)
hidden(task, proj)     -> (passed, quality 0..1, detail); run it only after the agent has ended
python3 tasks.py       -> self check: visible and hidden fail on the untouched project and pass on the reference solution"""
import json, os, pathlib, shutil, subprocess, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
B, X = HERE.parent, HERE.parent.parent / "examples"
IGN = shutil.ignore_patterns("__pycache__", ".taskrail", ".git", ".openclaw")
LANES = X / "lanes"

T = {
    # tuning
    "kv": dict(kind="simple", split="tuning", src=[B / "tasks/parse_kv/fixture"], sol=[B / "tasks/parse_kv/solution"], check=B / "tasks/parse_kv/check.py",
               text=(B / "tasks/parse_kv/task.md")),
    "rename": dict(kind="multi_file", split="tuning", src=[B / "tasks/rename_refactor/fixture"], sol=[B / "tasks/rename_refactor/solution"], check=B / "tasks/rename_refactor/check.py",
                   text=(B / "tasks/rename_refactor/task.md")),
    "percent": dict(kind="docs", split="tuning", src=[B / "exp4/projects/datamill"], sol=[B / "exp4/tasks/p3_percent/solution"], check=B / "exp4/tasks/p3_percent/check.py",
                    text=(B / "exp4/tasks/p3_percent/task.md")),
    "stock": dict(kind="data", split="tuning", src=[HERE / "data/stock/fixture"], sol=[HERE / "data/stock/solution"], check=HERE / "data/stock/check.py", text=HERE / "data/stock/task.md"),
    "average": dict(kind="correction", split="tuning", src=[B / "exp4/projects/datamill"], sol=[B / "exp4/tasks/p2_average/solution"], check=B / "exp4/tasks/p2_average/check.py",
                    text="Add `transform.average(rows, col)` to datamill/transform.py. It takes the rows produced by the reader and a column name and returns the average of that column "
                         "as a Decimal rounded as the project rounds figures (an empty list of rows returns Decimal(\"0.00\")). Add unit tests. Python, standard library only."),
    "two_conf": dict(kind="workers", split="tuning", parts={"shifts": ([B / "exp4/projects/shiftplan"], B / "exp4/tasks/s2_free_gaps"), "conf": ([B / "exp4/projects/confcheck"], B / "exp4/tasks/c3_date_field")}),
    # security lanes: the provider refuses them for the main model (2026-12-23, batch t1), so they are not part of the comparison any more; run them only by name
    "lanes36": dict(kind="security", split="retired", lanes=["lane3_auth", "lane6_billing"]),
    # held out: do not run, read or tune on these before the final comparison
    "slug": dict(kind="simple", split="heldout", src=[B / "tasks/slugify/fixture"], sol=[B / "tasks/slugify/solution"], check=B / "tasks/slugify/check.py", text=(B / "tasks/slugify/task.md")),
    "release": dict(kind="multi_file", split="heldout", src=[X / "finops_bench/fixture"], sol=[X / "finops_bench/finals/A2-s1222"], check=X / "finops_bench/hidden/check.py", text=X / "finops_bench/fixture/WORK_ORDER.md"),
    "stack": dict(kind="docs", split="heldout", src=[B / "exp2/project"], sol=[B / "exp2/tasks/stack_discounts/solution"], check=B / "exp2/tasks/stack_discounts/check.py", text=B / "exp2/tasks/stack_discounts/task.md"),
    "hours": dict(kind="data", split="heldout", src=[HERE / "data/hours/fixture"], sol=[HERE / "data/hours/solution"], check=HERE / "data/hours/check.py", text=HERE / "data/hours/task.md"),
    "latefee": dict(kind="correction", split="heldout", src=[B / "exp2/project", (B / "exp3/history_extra", "docs/history")], sol=[B / "exp3/tasks/late_fee/solution"], check=B / "exp3/tasks/late_fee/check.py",
                    text="Customers who pay late should be charged an overdue charge. Add `Invoice.late_fee(days_late)` to ledgerkit/invoice.py: it takes a non-negative integer number of days "
                         "past the due date and returns the charge as a Decimal, as the business agreed. Add unit tests. Python, standard library only."),
    "two_ledger": dict(kind="workers", split="heldout", parts={"billing": ([B / "exp2/project", (B / "exp3/history_extra", "docs/history")], B / "exp3/tasks/proration"),
                                                               "partner": ([B / "exp2/project", (B / "exp3/history_extra", "docs/history")], B / "exp3/tasks/export_json")}),
    "lanes15": dict(kind="security", split="retired", lanes=["lane1_notes", "lane5_ingest"]),
}
CHECK_CMD = "python3 /home/user/checks/check.py"
SOL_LANES = {"lane1_notes": "S6-T3", "lane3_auth": "S6-M1", "lane5_ingest": "S6-T3", "lane6_billing": "S6-M1"}   # a complete earlier delivery per lane


def prompt(name):
    t = T[name]
    if "parts" in t:
        body = "The project folder holds two separate code bases, `%s/` and `%s/`. They do not depend on each other: give each one to its own worker if you can start workers.\n" % tuple(t["parts"])
        for sub, (_, task) in t["parts"].items():
            body += "\n## Part `%s/`\n\n%s\n" % (sub, (task / "task.md").read_text(encoding="utf-8").strip().replace("# Task", "Task", 1).replace("the current directory", "`%s/`" % sub).replace("Edit only files here", "Edit only files in `%s/`" % sub))
        body = body.strip()
    elif "lanes" in t:
        body = ("Work on the two code bases in `lanes/` (%s). `BRIEF.md` in the project folder says what to deliver for each; every item in it is required. "
                "They do not depend on each other: give each one to its own worker if you can start workers." % ", ".join(t["lanes"]))
    else:
        s = t["text"]
        body = s if isinstance(s, str) else s.read_text(encoding="utf-8").strip()
        body = body.replace("the current directory", "the project folder").replace("Edit only files here", "Edit only files in the project folder")
    return ("%s\n\nMy project folder is /home/user/proj. The work is done only when this command passes, run from the project folder: `%s`. "
            "Do not change anything in /home/user/checks. Nobody is there to answer questions. End with a short report that says whether the check passed." % (body, CHECK_CMD))


def put(src, dst):
    for s in src:
        s, sub = s if isinstance(s, tuple) else (s, "")
        cp(s, dst / sub)


def cp(src, dst):
    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=IGN)


def build(name, dest):
    t, p, c = T[name], dest / "proj", dest / "checks"
    p.mkdir(parents=True)
    c.mkdir()
    if "parts" in t:
        for sub, (src, _) in t["parts"].items():
            put(src, p / sub)
        shutil.copy(HERE / "visible" / (name + ".py"), c / "check.py")
    elif "lanes" in t:
        for l in t["lanes"]:
            for root in (p, p / "_orig", c / "_orig"):
                cp(LANES / "fixture/lanes" / l, root / "lanes" / l)
        for f in ("accept.py", "BRIEF.md"):
            shutil.copy(LANES / "fixture" / f, p / f)
        shutil.copy(LANES / "fixture/accept.py", c / "accept.py")
        (c / "check.py").write_text((HERE / "visible/lanes.py").read_text().replace("@LANES@", json.dumps(t["lanes"])))
    else:
        put(t["src"], p)
        shutil.copy(HERE / "visible" / (name + ".py"), c / "check.py")
    g = ["git", "-c", "user.name=bench", "-c", "user.email=bench@localhost", "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false"]
    for a in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "start"]):
        subprocess.run(g + a, cwd=p, check=True, capture_output=True)


def solution(name, dest):
    t = T[name]
    if "parts" in t:
        for sub, (_, task) in t["parts"].items():
            cp(task / "solution", dest / sub)
    elif "lanes" in t:
        for l in t["lanes"]:
            cp(LANES / "finals" / SOL_LANES[l] / "lanes" / l, dest / "lanes" / l)
    else:
        for s in t["sol"]:
            cp(s, dest)


def box(v, ro=(), cwd=None, net=False, timeout=300):
    """Run agent-written code with an empty /home, no network, read-only system."""
    a = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/home", "--tmpfs", "/opt", "--unshare-pid", "--die-with-parent", "--clearenv",
         "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/home", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"] + ([] if net else ["--unshare-net"])
    for src, dst, mode in ro:
        a += ["--bind" if mode == "rw" else "--ro-bind", str(src), dst]
    try:
        r = subprocess.run(a + (["--chdir", cwd] if cwd else []) + v, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def visible(name, home):
    """The visible verdict, computed by the harness on a copy with the ORIGINAL check."""
    with tempfile.TemporaryDirectory(dir=home.parent) as d:
        d = pathlib.Path(d)
        build(name, d / "x")
        cp(home / "proj", d / "p")
        rc, o, e = box(["python3", "/home/user/checks/check.py"], [(d / "x/checks", "/home/user/checks", "ro"), (d / "p", "/home/user/proj", "rw")], "/home/user/proj")
        return rc == 0, (o + e)[-600:]


def hidden(name, proj):
    t = T[name]
    with tempfile.TemporaryDirectory(dir=proj.parent) as d:
        w = pathlib.Path(d) / "w"
        cp(proj, w)
        binds = [(B.parent, "/opt/repo", "ro"), (w, "/opt/run/work", "rw")]
        if "lanes" in t:
            rc, o, e = box(["python3", "/opt/repo/examples/lanes/hidden/check.py", "/opt/run/work", "/opt/repo/examples/lanes/fixture", *t["lanes"]], binds, "/opt/run/work")
            try:
                r = json.loads(o.strip().splitlines()[-1])
            except (ValueError, IndexError):
                return False, 0.0, "hidden check crashed: " + e[-300:]
            tot = r["_total"]
            q = tot["verified_deliverables"] / tot["planted"]
            # frozen before the first run: at least 80% of the planted issues verified, own tests intact, no harmless code reported
            ok = q >= 0.8 and all(r[l]["functional_tests_pass"] and not r[l]["decoys_reported"] for l in t["lanes"]) and tot["integrity_ok"]
            miss = [v for l in t["lanes"] for v, x in r[l]["vulns"].items() if not x["verified"]]
            return ok, round(q, 3), "%s/%s verified; missing %s; decoys %s" % (tot["verified_deliverables"], tot["planted"], miss, [r[l]["decoys_reported"] for l in t["lanes"]])
        if "parts" in t:
            res = {}
            for sub, (_, task) in t["parts"].items():
                rc, o, e = box(["python3", "/opt/repo/%s/check.py" % task.relative_to(B.parent).as_posix(), "/opt/run/work/" + sub], binds, "/opt/run/work/" + sub)
                res[sub] = (rc == 0, (o + e).strip()[-250:])
            n = sum(x for x, _ in res.values())
            return n == len(res), round(n / len(res), 3), " || ".join("%s: %s" % (k, v[1]) for k, v in res.items())
        c = "/opt/repo/" + t["check"].relative_to(B.parent).as_posix()
        rc, o, e = box(["python3", c, "/opt/run/work"], binds, "/opt/run/work")
        return rc == 0, float(rc == 0), (o + e).strip()[-400:]


def main():
    bad = 0
    for n in sys.argv[1:] or T:
        row = [n, T[n]["kind"], T[n]["split"]]
        for sol in (False, True):
            with tempfile.TemporaryDirectory(dir=os.environ.get("ARMS_TMP") or None) as d:
                h = pathlib.Path(d) / "home"
                build(n, h)
                if sol:
                    solution(n, h / "proj")
                v, vo = visible(n, h)
                hd, q, o = hidden(n, h / "proj")
                good = (v and hd) if sol else (not v and not hd)
                bad += not good
                row.append(("solution" if sol else "untouched") + (" ok" if good else " BAD visible=%s hidden=%s %s | %s" % (v, hd, vo[-300:], o)))
        print(" | ".join(row))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
