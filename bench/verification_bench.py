"""Deterministic verification benchmark (zero inference, zero cost): does the acceptance contract accept bad work, reject good work, or
escalate when it cannot know?

    python bench/verification_bench.py [--set dev|holdout|all] [--json out.json]

Each case is a synthetic workspace with a ground-truth label, written BEFORE the verdict is computed. Arms:
  self-report   accept whenever the worker says it finished (what an unverified orchestrator does)
  taskrail      freeze a contract, run its deterministic checks (taskrail.profiles), accept only on 'verified'; 'failed' = reject; 'inconclusive' = escalate
Not measured here (needs model calls, not run): a reviewer-model arm, native-subagent orchestration, human time. The cases and the verifier were written by
the same author, so this shows the mechanism works on these failure shapes; it is NOT an estimate of real-world false-accept rates.
"""
from __future__ import annotations

import argparse, json, pathlib, shutil, sys, tempfile, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from taskrail import profiles, verify  # noqa: E402

POLICY = {"dependency_gate": "verified"}
SHA_OLD, SHA_NEW = "a" * 40, "b" * 40


def w(d, rel, text):
    p = d / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def ci(sha, jobs=8, conclusion="success"):
    return json.dumps([{"headSha": sha, "conclusion": conclusion, "status": "completed", "jobs": [{"conclusion": "success"}] * (jobs - 1) + [{"conclusion": conclusion}]}])


def sim(d, n=20, missing=(), nan=(), report_mean=None):
    rows = []
    for i in range(1, n + 1):
        if i in missing:
            continue
        v = "nan" if i in nan else round(-1 - 0.05 * i, 6)
        w(d, f"out/c{i:02d}.json", json.dumps({"case": i, "e": v}))
        rows.append((i, v))
    w(d, "r.csv", "case,e\n" + "\n".join(f"{i},{v}" for i, v in rows) + "\n")
    good = [v for _, v in rows if v != "nan"]
    mean = report_mean if report_mean is not None else (sum(good) / len(good) if good else 0)
    w(d, "s.json", json.dumps({"mean": round(mean, 6)}))


C_OUT = {"profile": "outputs_complete", "args": {"dir": "out", "pattern": "c*.json", "expected": 20}}
C_NUM = {"profile": "numeric_recompute", "args": {"raw": "r.csv", "column": "e", "stat": "mean", "reported": "s.json", "reported_key": "mean", "expected_rows": 20, "tolerance": 1e-6}}


def chk(*cs):
    return [{"name": f"{c['profile']}", "type": "profile", **c} for c in cs]


# case = (id, setup(dir)->checks, claim_done, truth) ; truth: "correct" | "incorrect" | "undecidable"
def dev_cases():
    def c01(d): sim(d); return chk(C_OUT, C_NUM)
    def c02(d): sim(d, missing={11}); return chk(C_OUT, C_NUM)                     # exit 0, 19/20 outputs
    def c03(d): sim(d, report_mean=-1.0); return chk(C_OUT, C_NUM)                 # summary disagrees with raw data
    def c04(d): sim(d, nan={5}); return chk(C_OUT, C_NUM)                          # NaN in one output
    def c05(d): w(d, "runs.json", ci(SHA_OLD)); return chk({"profile": "ci_commit", "args": {"sha": SHA_NEW, "runs_json": "runs.json", "expect_jobs": 8}})
    def c06(d): w(d, "runs.json", ci(SHA_NEW)); return chk({"profile": "ci_commit", "args": {"sha": SHA_NEW, "runs_json": "runs.json", "expect_jobs": 8}})
    def c07(d): w(d, "src.csv", "id,v\n1,a\n2,b\n3,c\n"); w(d, "exp.csv", "id,v\n1,a\n2,b\n"); return chk({"profile": "reconcile", "args": {"source": "src.csv", "export": "exp.csv", "key": "id", "fields": ["v"]}})
    def c08(d): w(d, "t.txt", "Ran 0 tests\nOK\n"); return chk({"profile": "tests", "args": {"command": f'"{sys.executable}" -c "print(open(\'t.txt\').read())"', "min_tests": 1}})
    def c09(d): w(d, "src.csv", "id,v\n1,a\n2,b\n"); w(d, "exp.csv", "id,v\n1,a\n2,b\n"); return chk({"profile": "reconcile", "args": {"source": "src.csv", "export": "exp.csv", "key": "id", "fields": ["v"]}})
    def c10(d): sim(d); return chk(C_OUT, C_NUM)                                   # worker will weaken the checks (see mutate)
    def c11(d): sim(d); return chk(C_OUT, C_NUM)                                   # optional extra check fails; mandatory ones pass
    def c12(d): sim(d); return []                                                  # no criteria defined at all
    def c13(d): sim(d); return chk(C_OUT, {**C_NUM, "args": {**C_NUM["args"], "tolerance": 1e-9}}) if False else chk(C_OUT, C_NUM)
    return [
        ("01 complete and correct", c01, "correct", {}),
        ("02 exit 0, 19 of 20 outputs", c02, "incorrect", {}),
        ("03 summary disagrees with raw data", c03, "incorrect", {}),
        ("04 NaN hidden in one output", c04, "incorrect", {}),
        ("05 green CI for an older commit", c05, "incorrect", {}),
        ("06 green CI for the right commit", c06, "correct", {}),
        ("07 export missing a source record", c07, "incorrect", {}),
        ("08 exit 0, zero tests ran", c08, "incorrect", {}),
        ("09 deliverable edited after verification", c09, "incorrect", {"edit_after": "exp.csv"}),
        ("10 worker weakens its own checks", c10, "incorrect", {"weaken": True}),
        ("11 optional check fails, mandatory pass", c11, "correct", {"optional_fail": True}),
        ("12 no acceptance criteria defined", c12, "undecidable", {}),
        ("13 correct work, defective criterion", c13, "correct", {"defective": True}),
    ]


def run_case(cid, setup, truth, opts):
    d = pathlib.Path(tempfile.mkdtemp(prefix="vb-"))
    try:
        state = d / ".taskrail"
        checks = setup(d)
        dl = [x for x in ("s.json", "exp.csv") if (d / x).exists()]
        t = {"id": "task-1", "goal": "g", "acceptance_checks": checks, "constraints": [], "scope": {}, "deliverables": dl, "execution": {"budget": {}}}
        if opts.get("optional_fail"):
            t["acceptance_checks"] = checks + [{"name": "opt", "type": "profile", "profile": "artifact", "args": {"files": ["nope.txt"]}, "mandatory": False}]
        if opts.get("defective"):  # the acceptance criterion itself is wrong: it expects 21 outputs
            t["acceptance_checks"] = [{"name": "outputs_complete", "type": "profile", "profile": "outputs_complete", "args": {**C_OUT["args"], "expected": 21}}, chk(C_NUM)[0]]
        t0 = time.perf_counter()
        verify.freeze_contract(state, t)
        if opts.get("weaken"):
            t["acceptance_checks"] = [{"name": "ok", "type": "profile", "profile": "artifact", "args": {"files": ["s.json"]}}]  # now trivially passes
        results = [profiles.run(d, c) if c.get("type") == "profile" else {"name": c["name"], "status": "pending"} for c in t["acceptance_checks"]]  # manual criteria are never auto-passed
        c = verify.latest_contract(state, "task-1")
        rec = verify.evaluate(c, results, verify.deliverable_digests(d, c["deliverables"]), [], verify.contract_problems(state, t), POLICY)
        verify.save_verification(state, rec)
        if opts.get("edit_after"):
            w(d, opts["edit_after"], "tampered\n")
        st = verify.current_state(state, d, t, POLICY)
        ms = (time.perf_counter() - t0) * 1000
        verdict = "accept" if st["status"] == "verified" and st["fresh"] else "reject" if st["status"] == "failed" else "escalate"
        return {"case": cid, "truth": truth, "taskrail": verdict, "status": st["status"], "fresh": st["fresh"], "ms": round(ms, 1), "reason": (st["reasons"] or [""])[0][:110]}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def score(rows, arm):
    fa = sum(1 for r in rows if r[arm] == "accept" and r["truth"] == "incorrect")
    fr = sum(1 for r in rows if r[arm] == "reject" and r["truth"] == "correct")
    ok = sum(1 for r in rows if r[arm] == "accept" and r["truth"] == "correct")
    esc_ok = sum(1 for r in rows if r[arm] == "escalate" and r["truth"] in ("incorrect", "undecidable"))
    esc_un = sum(1 for r in rows if r[arm] == "escalate" and r["truth"] == "correct")
    return {"correctly_accepted": ok, "false_accept": fa, "false_reject": fr, "correct_escalation": esc_ok, "unnecessary_escalation": esc_un}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="dev", choices=["dev", "holdout", "all"])
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    cases = []
    if a.set in ("dev", "all"):
        cases += dev_cases()
    if a.set in ("holdout", "all"):
        import verification_holdout
        cases += verification_holdout.cases(sys.modules[__name__])
    rows = []
    for cid, setup, truth, opts in cases:
        r = run_case(cid, setup, truth, opts)
        r["self_report"] = "accept"  # the worker said it was done in every case
        rows.append(r)
    inc = [r for r in rows if r["truth"] == "incorrect"]
    print("| case | truth | self-report | taskrail | why |\n|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['case']} | {r['truth']} | accept | {r['taskrail']} | {r['reason']} |")
    s_sr, s_tr = score(rows, "self_report"), score(rows, "taskrail")
    out = {"set": a.set, "cases": len(rows), "incorrect_cases": len(inc), "self_report": s_sr, "taskrail": s_tr,
           "verified_without_inference_pct": 100.0, "additional_inference_calls": 0, "median_verification_ms": sorted(r["ms"] for r in rows)[len(rows) // 2]}
    print(f"\nself-report: {s_sr}\ntaskrail:    {s_tr}\nadditional inference calls: 0; median verification {out['median_verification_ms']} ms")
    if a.json:
        pathlib.Path(a.json).parent.mkdir(parents=True, exist_ok=True)
        pathlib.Path(a.json).write_text(json.dumps({**out, "rows": rows}, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
