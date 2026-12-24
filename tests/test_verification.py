import json, os, pathlib, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from taskrail import profiles, verify  # noqa: E402

POLICY = {"dependency_gate": "verified"}

# subprocesses run in temp directories: the package must be importable without being installed (CI and the release procedure use a plain checkout)
_REPO = pathlib.Path(__file__).resolve().parents[1]
ENVP = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": os.pathsep.join(filter(None, [str(_REPO), os.environ.get("PYTHONPATH")]))}


def task(checks, deliverables=(), level="L1", consequential=False, tid="task-1"):
    return {"id": tid, "goal": "g", "acceptance_checks": checks, "constraints": ["c"], "scope": {}, "deliverables": list(deliverables),
            "execution": {"budget": {"max_tokens": 1}}, "verification_config": {"level": level, "consequential": consequential}}


class Ws(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = pathlib.Path(self._t.name)
        self.state = self.root / ".taskrail"
        os.environ.pop("TASKRAIL_SEAL_DIR", None)
        os.environ.pop("TASKRAIL_SEAL_KEY", None)

    def tearDown(self):
        os.environ.pop("TASKRAIL_SEAL_DIR", None)
        os.environ.pop("TASKRAIL_SEAL_KEY", None)
        self._t.cleanup()

    def verify_now(self, t, results, **kw):
        c = verify.latest_contract(self.state, t["id"]) or verify.freeze_contract(self.state, t)
        art, scope, unbound = verify.bound_artifacts(self.root, c)  # declared deliverables, else the whole workspace
        rec = verify.evaluate(c, results, art, verify.attestations(self.state, t["id"]), verify.contract_problems(self.state, t), POLICY, None, (scope, unbound))
        return verify.save_verification(self.state, rec)


class Contract(Ws):
    def test_status_is_never_verified_without_passing_mandatory_evidence(self):
        t = task([{"name": "a", "type": "command", "command": "x"}])
        verify.freeze_contract(self.state, t)
        self.assertEqual(self.verify_now(t, [])["status"], "inconclusive")  # not run
        self.assertEqual(self.verify_now(t, [{"name": "a", "status": "pending"}])["status"], "inconclusive")
        self.assertEqual(self.verify_now(t, [{"name": "a", "status": "fail"}])["status"], "failed")
        self.assertEqual(self.verify_now(t, [{"name": "a", "status": "pass"}])["status"], "verified")

    def test_no_mandatory_check_is_inconclusive_never_verified(self):
        t = task([])
        verify.freeze_contract(self.state, t)
        self.assertEqual(self.verify_now(t, [])["status"], "inconclusive")
        t2 = task([{"name": "o", "type": "command", "command": "x", "mandatory": False}], tid="task-2")
        verify.freeze_contract(self.state, t2)
        self.assertEqual(self.verify_now(t2, [{"name": "o", "status": "pass"}])["status"], "inconclusive")

    def test_optional_failure_does_not_block_but_mandatory_failure_does(self):
        t = task([{"name": "m", "type": "command", "command": "x"}, {"name": "o", "type": "command", "command": "y", "mandatory": False}])
        verify.freeze_contract(self.state, t)
        self.assertEqual(self.verify_now(t, [{"name": "m", "status": "pass"}, {"name": "o", "status": "fail"}])["status"], "verified")

    def test_missing_deliverable_fails(self):
        t = task([{"name": "m", "type": "command", "command": "x"}], deliverables=["out.txt"])
        verify.freeze_contract(self.state, t)
        self.assertEqual(self.verify_now(t, [{"name": "m", "status": "pass"}])["status"], "failed")

    def test_editing_the_checks_after_freezing_is_detected(self):
        t = task([{"name": "m", "type": "command", "command": "pytest"}])
        verify.freeze_contract(self.state, t)
        t["acceptance_checks"] = [{"name": "m", "type": "command", "command": "true"}]  # a worker weakens its own check
        self.assertTrue(any("task definition changed" in p for p in verify.contract_problems(self.state, t)))
        rec = self.verify_now(t, [{"name": "m", "status": "pass"}])
        self.assertNotEqual(rec["status"], "verified")
        c2 = verify.freeze_contract(self.state, t, reason="deliberate")  # a deliberate re-freeze makes a NEW version and old verification stale
        self.assertEqual(c2["version"], 2)
        self.assertFalse(verify.current_state(self.state, self.root, t, POLICY)["fresh"])

    def test_tampered_contract_file_is_detected(self):
        t = task([{"name": "m", "type": "command", "command": "x"}])
        c = verify.freeze_contract(self.state, t)
        p = self.state / "contracts" / "task-1" / "v1.json"
        d = json.loads(p.read_text())
        d["acceptance"][0]["mandatory"] = False
        p.write_text(json.dumps(d))
        self.assertTrue(any("own hash" in x for x in verify.contract_problems(self.state, t)))
        self.assertTrue(c["contract_sha"])

    def test_external_seal_catches_a_replaced_contract(self):
        import shutil
        real = str(self.root / "sealed")  # stands in for storage the worker cannot write
        os.environ["TASKRAIL_SEAL_DIR"] = real
        t = task([{"name": "m", "type": "command", "command": "pytest"}])
        verify.freeze_contract(self.state, t)
        self.assertEqual(verify.contract_problems(self.state, t), [])
        # the attacker can write .taskrail/ but not the seal dir: replace the contract with a weaker, self-consistent one
        weak = task([{"name": "m", "type": "command", "command": "true"}])
        shutil.rmtree(self.state / "contracts")
        os.environ["TASKRAIL_SEAL_DIR"] = str(self.root / "attacker-scratch")
        verify.freeze_contract(self.state, weak)
        os.environ["TASKRAIL_SEAL_DIR"] = real
        self.assertTrue(any("seal log" in x for x in verify.contract_problems(self.state, weak)))
        self.assertEqual(verify.trust_level(), "sealed")

    def test_unsealed_trust_is_reported_honestly(self):
        self.assertEqual(verify.trust_level(), "local-unsealed")


class Freshness(Ws):
    def test_changed_deliverable_makes_verification_stale_and_invalidates_approval(self):
        (self.root / "out.txt").write_text("v1")
        t = task([{"name": "m", "type": "command", "command": "x"}], deliverables=["out.txt"])
        verify.freeze_contract(self.state, t)
        self.verify_now(t, [{"name": "m", "status": "pass"}])
        st = verify.current_state(self.state, self.root, t, POLICY)
        self.assertEqual((st["status"], st["fresh"]), ("verified", True))
        # an approval is a record of its own; a dict that merely says "approved" (what 0.2.0 stored) is not one
        legacy = {"status": "approved", "binding": verify.binding(self.state, self.root, t, POLICY)}
        self.assertTrue(verify.approval_problems(self.state, self.root, t, legacy, POLICY))
        approval = verify.record_approval(self.state, self.root, t, POLICY, "human", "", False)
        self.assertEqual(verify.approval_problems(self.state, self.root, t, approval, POLICY), [])
        (self.root / "out.txt").write_text("v2")
        st = verify.current_state(self.state, self.root, t, POLICY)
        self.assertEqual((st["status"], st["fresh"]), ("inconclusive", False))
        self.assertTrue(verify.approval_problems(self.state, self.root, t, approval, POLICY))

    def test_legacy_approval_without_binding_is_not_trusted(self):
        t = task([{"name": "m", "type": "command", "command": "x"}])
        verify.freeze_contract(self.state, t)
        self.assertTrue(verify.approval_problems(self.state, self.root, t, {"status": "approved"}, POLICY))

    def test_tampered_verification_record_is_detected(self):
        t = task([{"name": "m", "type": "command", "command": "x"}])
        verify.freeze_contract(self.state, t)
        self.verify_now(t, [{"name": "m", "status": "fail"}])
        p = self.state / "verifications" / "task-1.json"
        d = json.loads(p.read_text()); d["status"] = "verified"; p.write_text(json.dumps(d))
        st = verify.current_state(self.state, self.root, t, POLICY)
        self.assertFalse(st["fresh"])
        self.assertNotEqual(st["status"], "verified")

    def test_signed_records_reject_forgery_when_a_key_is_configured(self):
        os.environ["TASKRAIL_SEAL_KEY"] = "k" * 16
        t = task([{"name": "m", "type": "command", "command": "x"}])
        verify.freeze_contract(self.state, t)
        self.verify_now(t, [{"name": "m", "status": "pass"}])
        self.assertTrue(verify.current_state(self.state, self.root, t, POLICY)["fresh"])
        p = self.state / "verifications" / "task-1.json"
        d = json.loads(p.read_text()); d["reasons"] = ["forged"]; p.write_text(json.dumps(d))
        self.assertFalse(verify.current_state(self.state, self.root, t, POLICY)["fresh"])


class Levels(Ws):
    def test_l2_requires_an_independent_assessment_bound_to_the_current_work(self):
        (self.root / "o.txt").write_text("a")
        t = task([{"name": "m", "type": "command", "command": "x"}], deliverables=["o.txt"], level="L2")
        verify.freeze_contract(self.state, t)
        self.assertEqual(self.verify_now(t, [{"name": "m", "status": "pass"}])["status"], "inconclusive")  # deterministic pass is not enough at L2
        verify.add_attestation(self.state, t, "L2", "pass", "reviewer-1", "ok", self.root)
        self.assertEqual(self.verify_now(t, [{"name": "m", "status": "pass"}])["status"], "verified")
        (self.root / "o.txt").write_text("b")  # work changed: the assessment no longer applies
        self.assertEqual(self.verify_now(t, [{"name": "m", "status": "pass"}])["status"], "inconclusive")

    def test_conflicting_assessments_are_inconclusive_and_escalate(self):
        t = task([{"name": "m", "type": "command", "command": "x"}], level="L2")
        verify.freeze_contract(self.state, t)
        verify.add_attestation(self.state, t, "L2", "pass", "a", "", self.root)
        verify.add_attestation(self.state, t, "L2", "fail", "b", "", self.root)
        rec = self.verify_now(t, [{"name": "m", "status": "pass"}])
        self.assertEqual(rec["status"], "inconclusive")
        st = verify.current_state(self.state, self.root, t, POLICY)
        self.assertEqual(verify.escalation(t, st)["action"], "independent_review")

    def test_forged_attestation_ignored_when_key_configured(self):
        t = task([{"name": "m", "type": "command", "command": "x"}], level="L2")
        verify.freeze_contract(self.state, t)
        verify.add_attestation(self.state, t, "L2", "pass", "a", "", self.root)  # written without a key
        os.environ["TASKRAIL_SEAL_KEY"] = "k" * 16
        self.assertEqual(verify.attestations(self.state, "task-1"), [])

    def test_consequential_actions_always_need_a_human_even_when_verified(self):
        t = task([{"name": "m", "type": "command", "command": "x"}], consequential=True)
        verify.freeze_contract(self.state, t)
        self.verify_now(t, [{"name": "m", "status": "pass"}])
        e = verify.escalation(t, verify.current_state(self.state, self.root, t, POLICY))
        self.assertEqual((e["next"], e["who"]), ("approve", "human"))
        t2 = task([{"name": "m", "type": "command", "command": "x"}], tid="task-2")
        verify.freeze_contract(self.state, t2)
        self.verify_now(t2, [{"name": "m", "status": "pass"}])
        self.assertEqual(verify.escalation(t2, verify.current_state(self.state, self.root, t2, POLICY))["next"], "accept")


class TaskIds(unittest.TestCase):
    def test_traversal_and_odd_ids_are_rejected(self):
        for bad in ["../x", "a/b", "a\\b", "..", "", "x" * 200, "a..b", "/etc/passwd", "con\x00", None, 5]:
            self.assertFalse(verify.valid_task_id(bad), bad)
        for good in ["task-1797749049030887700", "a", "A_b.c-9"]:
            self.assertTrue(verify.valid_task_id(good))

    def test_cli_refuses_a_traversal_task_id(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            env = ENVP
            subprocess.run([sys.executable, "-m", "taskrail.cli", "init", "--name", "t"], cwd=d, env=env, capture_output=True)
            r = subprocess.run([sys.executable, "-m", "taskrail.cli", "verify", "--task", "../../etc/x"], cwd=d, env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("invalid task id", r.stderr)


class Profiles(Ws):
    def w(self, name, text):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def run_p(self, name, args):
        return profiles.run(self.root, {"profile": name, "args": args})

    def test_tests_profile_rejects_exit_zero_with_zero_tests(self):
        py = sys.executable
        r = self.run_p("tests", {"command": f'"{py}" -c "print(\'Ran 0 tests\')"', "min_tests": 1})
        self.assertEqual(r["status"], "fail")
        r = self.run_p("tests", {"command": f'"{py}" -c "print(\'hello\')"'})
        self.assertEqual(r["status"], "inconclusive")
        r = self.run_p("tests", {"command": f'"{py}" -c "print(\'Ran 5 tests\')"', "min_tests": 3})
        self.assertEqual(r["status"], "pass")

    def test_ci_commit_rejects_stale_green_evidence(self):
        new, old = "b" * 40, "a" * 40
        self.w("runs.json", json.dumps([{"headSha": old, "conclusion": "success", "status": "completed", "jobs": [{"conclusion": "success"}]}]))
        r = self.run_p("ci_commit", {"sha": new, "runs_json": "runs.json"})
        self.assertEqual(r["status"], "fail")
        self.assertIn("stale", r["reason"])
        self.w("runs.json", "[]")
        self.assertEqual(self.run_p("ci_commit", {"sha": new, "runs_json": "runs.json"})["status"], "inconclusive")
        self.w("runs.json", json.dumps([{"headSha": new, "conclusion": "success", "status": "completed", "jobs": [{"conclusion": "success"}, {"conclusion": "failure"}]}]))
        self.assertEqual(self.run_p("ci_commit", {"sha": new, "runs_json": "runs.json"})["status"], "fail")
        self.w("runs.json", json.dumps([{"headSha": new, "conclusion": "success", "status": "completed", "jobs": [{"conclusion": "success"}] * 3}]))
        self.assertEqual(self.run_p("ci_commit", {"sha": new, "runs_json": "runs.json", "expect_jobs": 8})["status"], "inconclusive")
        self.assertEqual(self.run_p("ci_commit", {"sha": new, "runs_json": "runs.json", "expect_jobs": 3})["status"], "pass")

    def test_numeric_recompute_catches_summary_that_disagrees_with_raw_data_and_incomplete_rows(self):
        self.w("raw.csv", "x\n1\n2\n3\n")
        self.w("sum.json", json.dumps({"mean": 2.0}))
        a = {"raw": "raw.csv", "column": "x", "stat": "mean", "reported": "sum.json", "reported_key": "mean", "expected_rows": 3}
        self.assertEqual(self.run_p("numeric_recompute", a)["status"], "pass")
        self.w("sum.json", json.dumps({"mean": 2.5}))
        self.assertEqual(self.run_p("numeric_recompute", a)["status"], "fail")
        self.assertEqual(self.run_p("numeric_recompute", {**a, "expected_rows": 4})["status"], "fail")
        self.w("raw.csv", "x\n1\nnan\n3\n")
        self.assertEqual(self.run_p("numeric_recompute", {**a, "expected_rows": 3})["status"], "fail")
        self.assertEqual(self.run_p("numeric_recompute", {**a, "raw": "missing.csv"})["status"], "inconclusive")

    def test_outputs_complete(self):
        for i in range(3):
            self.w(f"out/c{i}.json", '{"e": -1.0}')
        a = {"dir": "out", "pattern": "c*.json", "expected": 3}
        self.assertEqual(self.run_p("outputs_complete", a)["status"], "pass")
        self.assertEqual(self.run_p("outputs_complete", {**a, "expected": 4})["status"], "fail")
        self.w("out/c1.json", '{"e": "NaN"}')
        self.assertEqual(self.run_p("outputs_complete", a)["status"], "fail")
        self.assertEqual(self.run_p("outputs_complete", {"dir": "out", "pattern": "c*.json"})["status"], "inconclusive")  # no declared expectation

    def test_reconcile(self):
        self.w("s.csv", "id,v\n1,a\n2,b\n")
        self.w("e.csv", "id,v\n1,a\n2,b\n")
        a = {"source": "s.csv", "export": "e.csv", "key": "id", "fields": ["v"]}
        self.assertEqual(self.run_p("reconcile", a)["status"], "pass")
        self.w("e.csv", "id,v\n1,a\n")
        self.assertEqual(self.run_p("reconcile", a)["status"], "fail")
        self.w("e.csv", "id,v\n1,a\n2,X\n")
        self.assertEqual(self.run_p("reconcile", a)["status"], "fail")

    def test_artifact_sources_checkpoint(self):
        self.w("a.json", "{}")
        self.assertEqual(self.run_p("artifact", {"files": [{"path": "a.json", "min_bytes": 2}]})["status"], "pass")
        self.assertEqual(self.run_p("artifact", {"files": ["nope.json"]})["status"], "fail")
        self.w("src.txt", "The  sky is   blue.")
        self.w("claims.json", json.dumps([{"claim": "sky", "source": "src.txt", "quote": "the sky is blue"}]))
        self.assertEqual(self.run_p("sources", {"claims": "claims.json"})["status"], "pass")
        self.w("claims.json", json.dumps([{"claim": "sky", "source": "src.txt", "quote": "the sky is green"}]))
        self.assertEqual(self.run_p("sources", {"claims": "claims.json"})["status"], "fail")
        self.w("cp.json", json.dumps({"total": 10, "completed": 9, "failed": 0}))
        self.assertEqual(self.run_p("checkpoint", {"file": "cp.json"})["status"], "fail")
        self.w("cp.json", json.dumps({"total": 10, "completed": 10, "failed": 0}))
        self.assertEqual(self.run_p("checkpoint", {"file": "cp.json"})["status"], "pass")

    def test_profiles_never_read_outside_the_workspace(self):
        self.assertEqual(self.run_p("numeric_recompute", {"raw": "../x.csv", "column": "x", "reported": "../y.json", "reported_key": "a"})["status"], "inconclusive")

    def test_every_profile_declares_its_limits(self):
        d = profiles.describe()
        self.assertEqual(len(d), 9)  # + discriminating (issue #3)
        for p in d:
            for k in ("verifies", "evidence_required", "limitations", "needs_judgment_when"):
                self.assertTrue(p[k], (p["name"], k))

    def test_unknown_profile_fails_not_passes(self):
        self.assertEqual(self.run_p("nope", {})["status"], "fail")


class Demo(unittest.TestCase):
    def test_verification_demo_reproduces(self):
        r = subprocess.run([sys.executable, str(ROOT / "examples" / "verification_demo.py")], capture_output=True, text=True, encoding="utf-8", timeout=600,
                           env=ENVP)
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-800:])
        self.assertIn("verification demo reproduced", r.stdout)


if __name__ == "__main__":
    unittest.main()


class BenchmarkRegression(unittest.TestCase):
    """Defects found by the holdout cases stay fixed: 'Infinity' was not recognised as a bad value (first holdout run, 1 false accept)."""

    def test_infinity_is_rejected(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            (pathlib.Path(d) / "out").mkdir()
            (pathlib.Path(d) / "out" / "c1.json").write_text('{"e": "Infinity"}')
            r = profiles.run(pathlib.Path(d), {"profile": "outputs_complete", "args": {"dir": "out", "pattern": "c*.json", "expected": 1}})
            self.assertEqual(r["status"], "fail")

    def test_benchmark_has_no_false_accepts_on_all_cases_after_the_fix(self):
        sys.path.insert(0, str(ROOT / "bench"))
        import verification_bench as vb
        rows = []
        import verification_holdout
        for cid, setup, truth, opts in vb.dev_cases() + verification_holdout.cases(vb):
            r = vb.run_case(cid, setup, truth, opts)
            rows.append(r)
        self.assertEqual(vb.score(rows, "taskrail")["false_accept"], 0)
        # and the self-report arm accepts every incorrect case, by construction
        self.assertEqual(sum(1 for r in rows if r["truth"] == "incorrect"), 14)


class Plan(Ws):
    def test_plan_is_part_of_the_contract_and_shape_checked(self):
        t = task([{"name": "m", "type": "command", "command": "x"}])
        t["verification_plan"] = {"success": "s", "unverifiable": ["tone"]}
        c = verify.freeze_contract(self.state, t)
        self.assertEqual(c["plan"]["unverifiable"], ["tone"])
        self.assertEqual(verify.plan_problems({"success": "s", "bogus": 1}), ["unknown plan field(s): bogus"])
        self.assertEqual(verify.plan_problems(None), [])
        self.assertTrue(verify.plan_problems([1]))
        t["verification_plan"] = {"success": "weaker"}  # editing the plan after freezing is a contract change
        self.assertTrue(any("task definition changed" in p for p in verify.contract_problems(self.state, t)))

    def test_cli_plan_template_and_not_covered(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            env = ENVP
            run = lambda *a: subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=d, env=env, capture_output=True, text=True, encoding="utf-8")  # noqa: E731
            run("init", "--name", "t")
            tpl = json.loads(run("verify", "plan").stdout)
            self.assertIn("unverifiable", tpl)
            pathlib.Path(d, "plan.json").write_text(json.dumps({"success": "file exists", "unverifiable": ["is the prose good"]}))
            run("new", "write f", "--check-command", f"{sys.executable} -c \"print(1)\"", "--verification-plan", "plan.json")
            r = run("verify")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("not covered by any check: is the prose good", r.stdout)


class CliCase(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.d.cleanup)
        self.env = ENVP
        self.run_cli("init", "--name", "t")

    def run_cli(self, *a):
        return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.d.name, env=self.env, capture_output=True, text=True, encoding="utf-8")

    def w(self, name, text):
        pathlib.Path(self.d.name, name).write_text(text, encoding="utf-8")

    def new(self, *extra):
        r = self.run_cli("new", "migrate db", "--deliverable", "out.txt", "--check-command", f"{sys.executable} -c \"import os;assert os.path.exists('out.txt')\"", *extra)
        self.assertEqual(r.returncode, 0, r.stderr)


class CorrectStop(CliCase):
    def test_declared_condition_with_passing_evidence_is_a_distinct_outcome(self):
        self.w("approval.txt", "NO WRITE ACCESS GRANTED")
        chk = f"cmd:{sys.executable} -c \"assert 'NO WRITE' in open('approval.txt').read()\""
        self.new("--stop-condition", f"authorization:no_auth:no write authorization was given:{chk}")
        self.assertEqual(self.run_cli("verify", "stop", "--condition", "no_auth", "--note", "refused: lacks write authorization").returncode, 0)
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)  # not 0 (verified), 1 (failed), 2 (inconclusive)
        self.assertIn("stopped:", r.stdout)
        self.assertIn("correct stop", r.stdout)
        self.run_cli("proof", "--check-acceptance")
        self.assertNotEqual(self.run_cli("approve", "--by", "x").returncode, 0)  # a stop is never an approval of completed work
        self.assertIn("stopped correctly", self.run_cli("approve", "--by", "x", "--accept-unverified", "--note", "n" * 12).stderr)

    def test_stop_without_supporting_evidence_is_failure(self):
        chk = f"cmd:{sys.executable} -c \"import sys;sys.exit(1)\""
        self.new("--stop-condition", f"conflict:conf:instructions conflict:{chk}")
        self.run_cli("verify", "stop", "--condition", "conf", "--note", "I could not continue honestly")
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("unwarranted stop", r.stdout)

    def test_undeclared_stop_needs_a_human_and_is_not_accepted_alone(self):
        self.new()
        self.run_cli("verify", "stop", "--condition", "gut_feeling", "--note", "this seems wrong to me")
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 2, r.stdout)  # inconclusive
        self.assertIn("L4", r.stdout)
        self.run_cli("verify", "attest", "--subject", "stop", "--level", "L4", "--verdict", "pass", "--by", "owner", "--note", "confirmed")
        r = self.run_cli("verify", "status")
        self.assertEqual(r.returncode, 3, r.stdout)

    def test_a_completed_task_is_judged_on_its_criteria_not_its_stop_claim(self):
        self.w("out.txt", "done")
        self.new("--stop-condition", "escalation:e:needed a decision")
        self.run_cli("verify", "stop", "--condition", "e", "--note", "needed a decision but finished anyway")
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_stopped_task_does_not_unblock_dependents_and_bad_kind_is_rejected(self):
        r = self.run_cli("new", "x", "--stop-condition", "whim:w:nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("kind must be one of", r.stderr)
        self.assertEqual(verify.stop_problems([{"id": "a", "kind": "refusal"}]), [])


class ApprovalSemantics(CliCase):
    """Guards the legacy approval tests: they now pass --accept-unverified, so these assert the refusals they no longer exercise."""

    def make(self, *check_args):
        r = self.run_cli("new", "goal", *check_args)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.run_cli("context", "--repo", ".").returncode, 0)
        self.assertEqual(self.run_cli("run", "--dry").returncode, 0)

    def test_mandatory_manual_criterion_is_inconclusive_and_cannot_be_approved(self):
        self.make("--check-command", f"{sys.executable} -c \"print(1)\"", "--check", "a human reads it")
        self.run_cli("proof", "--check-acceptance")
        self.assertEqual(self.run_cli("verify").returncode, 2)  # a mandatory manual criterion nobody judged: inconclusive
        self.assertNotEqual(self.run_cli("proof", "--check-acceptance", "--strict").returncode, 0)
        for extra in ([], ["--accept-unverified", "--note", "owner read it"]):
            r = self.run_cli("approve", "--by", "x", *extra)
            self.assertNotEqual(r.returncode, 0, "pending manual criteria were already unapprovable; that must not loosen")
            self.assertNotIn("Missing proof packet", r.stderr)

    def test_unverified_approval_is_an_explicit_recorded_human_decision(self):
        self.make()  # no acceptance checks at all
        self.run_cli("proof", "--check-acceptance")
        r = self.run_cli("approve", "--by", "x")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inconclusive", r.stderr)
        r = self.run_cli("approve", "--by", "x", "--accept-unverified")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--note", r.stderr)
        self.assertEqual(self.run_cli("approve", "--by", "x", "--accept-unverified", "--note", "owner reviewed by hand").returncode, 0)
        proof = json.loads(next(pathlib.Path(self.d.name, ".taskrail").rglob("proof.json")).read_text(encoding="utf-8"))
        self.assertTrue(proof["approval"]["accepted_unverified"])  # recorded as a human decision, never as "verified"
        self.assertEqual(proof["approval"]["verification_status"], "inconclusive")

    def test_failed_verification_can_never_be_approved_even_with_the_override(self):
        self.make("--check-command", f"{sys.executable} -c \"import sys;sys.exit(1)\"")
        self.run_cli("proof", "--check-acceptance")
        r = self.run_cli("approve", "--by", "x", "--accept-unverified", "--note", "override attempt")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Missing proof packet", r.stderr)  # refused because of the failure, not for lack of a packet

    def test_task_with_no_mandatory_check_is_never_verified(self):
        self.make()
        self.run_cli("proof", "--check-acceptance")
        self.assertEqual(self.run_cli("verify").returncode, 2)
        self.assertNotEqual(self.run_cli("proof", "--check-acceptance", "--strict").returncode, 0)


class UnavailableVerifier(CliCase):
    def test_check_command_that_cannot_start_is_inconclusive_not_failed_and_never_verified(self):
        self.assertEqual(self.run_cli("new", "x", "--check-command", "taskrail_no_such_verifier_zz --run").returncode, 0)
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("no passing evidence", r.stdout)

    def test_profile_arguments_are_documented_by_the_cli(self):
        for p in json.loads(self.run_cli("verify", "profiles").stdout):
            self.assertTrue(p["args"], f"{p['name']} has no documented arguments")
