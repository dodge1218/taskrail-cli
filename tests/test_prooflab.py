import copy, json, pathlib, subprocess, sys, tempfile, unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import prooflab as pl  # noqa: E402

SUBS = REPO / "benchmarks" / "submissions"


def mini():
    def run(i, arm, ok, tok, usd):
        return {"run_id": f"t.{arm}.{i}", "task": "t", "arm": arm, "success": ok,
                "verification": {"method": "acceptance_check", "verified": True, "receipt": {"output_sha256": "0" * 64}},
                "tokens": {"processed": tok, "quality": "observed"}, "calls": 2,
                "cost": {"ledger_usd": {"value": usd, "quality": "calculated"}}}
    runs = [run(i, "A", i < 8, 1000, 0.10) for i in range(10)] + [run(i, "B", i < 8, 250, 0.05) for i in range(10)]
    return pl.build_submission(runs, sid="mini-test", evidence_class="controlled", title="mini", workload={"description": "d", "domain": "coding"},
                               environment={"worker_model": "m"}, arms=[{"id": "A", "description": "base"}, {"id": "B", "description": "treat"}],
                               baseline_arm="A", created="2026-01-01")


class SchemaAndSummary(unittest.TestCase):
    def test_valid_and_summary_math(self):
        s = mini()
        self.assertEqual(pl.validate_submission(s), [])
        v = s["summary"]["versus_baseline"]["B"]
        self.assertEqual(v["tokens_per_run_change_pct"], -75.0)
        self.assertEqual(v["tokens_per_verified_success_change_pct"], -75.0)
        self.assertEqual(v["cost_change"]["ledger_usd"]["per_verified_success_change_pct"], -50.0)
        self.assertEqual(v["success_rate_delta"], 0.0)
        self.assertTrue(v["success_ci_overlap"])
        self.assertIn("inconclusive", v["quality_reading"])

    def test_never_calls_parity_and_unverified_success_not_counted(self):
        s = mini()
        s["runs"][0]["verification"]["verified"] = False
        errs = pl.validate_submission(s)
        self.assertTrue(any("without verified" in e for e in errs))
        self.assertEqual(pl.summarize(s)["arms"]["A"]["verified_successes"], 7)

    def test_schema_rejects_bad_shapes(self):
        s = mini()
        for mut in (lambda x: x.update(schema="other"), lambda x: x["runs"][0].update(extra=1), lambda x: x.update(evidence_class="vibes"),
                    lambda x: x["runs"][0]["tokens"].update(quality="guess"), lambda x: x["workload"].update(sanitized=False)):
            t = copy.deepcopy(s)
            mut(t)
            self.assertTrue(pl.validate_submission(t), mut)

    def test_stale_summary_is_rejected(self):
        s = mini()
        s["summary"]["arms"]["A"]["runs"] = 99
        self.assertTrue(any("summary" in e for e in pl.validate_submission(s)))

    def test_cost_kinds_are_not_mixed_or_partially_summed(self):
        s = mini()
        del s["runs"][0]["cost"]["ledger_usd"]
        s["summary"] = pl.summarize(s)
        self.assertNotIn("cost", s["summary"]["arms"]["A"])  # one run lacks it: no silent partial sum

    def test_replication_rules(self):
        s = mini()
        s["evidence_class"] = "replication"
        s["summary"] = pl.summarize(s)
        self.assertTrue(any("replicates" in e for e in pl.validate_submission(s)))
        s["replicates"] = "nope"
        self.assertTrue(pl.validate_submission(s, {"x"}))
        self.assertEqual(pl.validate_submission(s, {"nope"}), [])

    def test_security_metrics(self):
        s = mini()
        for r in s["runs"][:10]:
            r["outcome"] = "verified" if r["success"] else "false_positive"
            r["human_review_minutes"] = 6
        s["summary"] = pl.summarize(s)
        a = s["summary"]["arms"]["A"]
        self.assertEqual(a["outcomes"]["verified"], 8)
        self.assertEqual(a["false_positive_rate"], 0.2)
        self.assertEqual(a["human_review_minutes_total"], 60)
        self.assertAlmostEqual(a["cost_per_verified_outcome"]["ledger_usd"], 0.125)


class Privacy(unittest.TestCase):
    def test_sanitize_and_scan(self):
        t = r"see C:\Users\jane\proj and /home/bob/x mail me@example.com key sk-abcdefghijklmnop1234 addr 10.0.0.12"
        c = pl.sanitize_text(t)
        for bad in ("jane", "bob", "me@example.com", "sk-abcdef", "10.0.0.12"):
            self.assertNotIn(bad, c)
        self.assertTrue(pl.scan_private({"a": [t]}))
        self.assertFalse(pl.scan_private({"a": [c]}))

    def test_private_text_blocks_validation(self):
        s = mini()
        s["notes"] = "/home/alice/data"
        self.assertTrue(any("private" in e for e in pl.validate_submission(s)))


class Committed(unittest.TestCase):
    def test_all_committed_submissions_validate(self):
        files = pl.find_submissions(SUBS)
        subs = [json.loads(f.read_text(encoding="utf-8")) for f in files]
        ids = {s["id"] for s in subs}
        self.assertGreaterEqual(len(subs), 6)
        for f, s in zip(files, subs):
            self.assertEqual(pl.validate_submission(s, ids), [], f)

    def test_normalized_primary_executions_and_report_numbers(self):
        by = {s["id"]: s for s in (json.loads(f.read_text(encoding="utf-8")) for f in pl.find_submissions(SUBS))}
        prim = ("exp2-bounded-context", "exp3-main", "exp4-supervision", "pilot-guarded-execution")
        self.assertEqual(sum(len(by[i]["runs"]) for i in prim), 798)
        a = by["exp2-bounded-context"]["summary"]["arms"]
        self.assertEqual((a["long"]["verified_successes"], a["bounded"]["verified_successes"]), (46, 44))
        self.assertEqual(round(a["long"]["tokens_per_run"] / 1000), 641)
        self.assertEqual(round(a["bounded"]["tokens_per_run"] / 1000), 170)
        self.assertAlmostEqual(a["long"]["cost"]["ledger_usd"]["per_verified_success"], 0.0249, places=4)
        self.assertAlmostEqual(a["bounded"]["cost"]["ledger_usd"]["per_verified_success"], 0.0159, places=4)
        e3 = by["exp3-main"]["summary"]["arms"]
        self.assertEqual((e3["long"]["verified_successes"], e3["incremental"]["verified_successes"]), (10, 1))
        self.assertEqual(by["exp4-supervision"]["summary"]["arms"]["A_none"]["verified_successes"], 36)

    def test_results_table_is_current(self):
        r = subprocess.run([sys.executable, "-m", "taskrail.prooflab", "tables", "--check", "--root", str(SUBS), "--out", str(REPO / "benchmarks" / "RESULTS.md")],
                           cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_zero_cost_demo_is_deterministic_and_matches_committed(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, str(REPO / "examples" / "proof_lab_demo.py"), "--out", d], cwd=REPO, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            got = (pathlib.Path(d) / "benchmark.json").read_text(encoding="utf-8")
        want = (SUBS / "controlled" / "demo-zero-cost" / "benchmark.json").read_text(encoding="utf-8")
        self.assertEqual(got.replace("\r\n", "\n"), want.replace("\r\n", "\n"))


if __name__ == "__main__":
    unittest.main()


class PairedStatistics(unittest.TestCase):
    def paired_sub(self, base_ok, treat_ok, margin=None):
        runs = []
        for i, (b, t) in enumerate(zip(base_ok, treat_ok)):
            for arm, ok, tok in (("A", b, 1000), ("B", t, 300)):
                runs.append({"run_id": f"t.{arm}.{i}", "task": f"t{i % 3}", "arm": arm, "block": i, "success": ok,
                             "verification": {"method": "acceptance_check", "verified": True, "receipt": {"output_sha256": "0" * 64}},
                             "tokens": {"processed": tok, "quality": "observed"}})
        s = pl.build_submission(runs, sid="paired-test", evidence_class="controlled", title="p", workload={"description": "d", "domain": "coding"},
                                environment={"worker_model": "m"}, arms=[{"id": "A", "description": "a"}, {"id": "B", "description": "b"}], baseline_arm="A",
                                created="2026-01-01")
        if margin:
            s["noninferiority_margin"] = margin
            s["summary"] = pl.summarize(s)
        return s

    def test_newcombe_properties(self):
        d, lo, hi = pl.newcombe_paired(10, 0, 0, 10)
        self.assertEqual(d, 0.0)
        self.assertEqual((lo, hi), (0.0, 0.0))  # identical outcomes in every pair: no uncertainty about the difference
        d, lo, hi = pl.newcombe_paired(8, 2, 2, 8)
        self.assertEqual(d, 0.0)
        self.assertLess(lo, 0.0)
        self.assertGreater(hi, 0.0)
        d, lo, hi = pl.newcombe_paired(0, 0, 10, 10)  # treatment wins every discordant pair
        self.assertAlmostEqual(d, 0.5)
        self.assertGreater(lo, 0.0)
        d2, lo2, hi2 = pl.newcombe_paired(0, 10, 0, 10)
        self.assertAlmostEqual(d2, -0.5)
        self.assertLess(hi2, 0.0)

    def test_overlap_is_not_equivalence_and_pairing_is_used(self):
        s = self.paired_sub([True] * 18 + [False] * 2, [True] * 16 + [False] * 4)
        v = s["summary"]["versus_baseline"]["B"]
        self.assertEqual(v["paired"]["pairs"], 20)
        self.assertIn("inconclusive", v["quality_reading"])
        self.assertNotIn("non-inferior at", v["quality_reading"])
        self.assertLess(v["paired"]["tokens_per_run_change_pct_ci95"][1], -60)

    def test_noninferiority_only_with_declared_margin_and_clearing_it(self):
        same = [True] * 30
        s = self.paired_sub(same, same, margin=0.2)
        self.assertIn("non-inferior at margin", s["summary"]["versus_baseline"]["B"]["quality_reading"])
        s = self.paired_sub([True] * 30, [True] * 20 + [False] * 10, margin=0.1)
        self.assertIn("NOT established", s["summary"]["versus_baseline"]["B"]["quality_reading"])

    def test_bootstrap_is_deterministic(self):
        a = self.paired_sub([True] * 12, [True] * 12)["summary"]
        b = self.paired_sub([True] * 12, [True] * 12)["summary"]
        self.assertEqual(pl.canonical(a), pl.canonical(b))

    def test_unpaired_runs_fall_back_and_say_so(self):
        s = mini()
        self.assertIn("unpaired", s["summary"]["versus_baseline"]["B"]["quality_reading"])
