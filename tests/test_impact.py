"""Deterministic integrity tests for local accounting (taskrail.impact) and community aggregation (taskrail.community).
No network, no model calls. Each test uses its own temporary impact home."""
import datetime as dt, json, os, pathlib, tempfile, unittest
from unittest import mock

from taskrail import community as C, impact as I

D = dt.date


class Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"TASKRAIL_IMPACT_HOME": self.tmp.name + "/impact"})
        self.env.start()
        self.store = C.Store(pathlib.Path(self.tmp.name) / "community.json")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def weekly_saving(self, week, net, key=None):
        s0 = D(2026, 11, 2) + dt.timedelta(weeks=week)
        return I.add_saving(key or f"w{week}", s0.isoformat(), (s0 + dt.timedelta(days=7)).isoformat(), net + 10, 10, 0,
                            "verified", "modeled", method="matched comparison")

    def ack(self, today=D(2026, 12, 21)):
        return lambda rep: self.store.ingest(rep, today)

    def ledger(self, rows):
        p = pathlib.Path(self.tmp.name) / "spend.jsonl"
        p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        return p


class LocalLedger(Home):
    def test_idempotent_ledger_import_and_restart(self):
        p = self.ledger([{"kind": "settle", "id": "a1", "ts": 1797800000, "in": 1000, "cached": 800, "out": 50, "usd": 0.01, "model": "m"},
                         {"kind": "reserve", "id": "a2"}])
        self.assertEqual(I.ingest_ledger(p), 1)
        self.assertEqual(I.ingest_ledger(p), 0)  # repeated import
        r = list(I.load_receipts().values())[0]  # a "restart": state comes back from disk
        self.assertEqual((r["fresh"], r["cache_read"], r["output"]), (200, 800, 50))  # no double counting of cached inside input

    def test_missing_usage_fields(self):
        p = self.ledger([{"kind": "settle", "id": "b1", "ts": 1797800000}])
        I.ingest_ledger(p)
        r = list(I.load_receipts().values())[0]
        self.assertEqual((r["fresh"], r["usd"]), (0, 0.0))

    def test_interrupted_write_is_skipped_not_fatal(self):
        self.weekly_saving(0, 100)
        with open(I.receipts_path(), "a", encoding="utf-8") as fh:
            fh.write('{"receipt_id": "torn", "kind": "sav')  # torn last line
        self.assertEqual(len(I.load_receipts()), 1)
        self.weekly_saving(1, 50)
        self.assertEqual(len(I.load_receipts()), 2)

    def test_upgrade_keeps_lifetime(self):
        self.weekly_saving(0, 100)
        cfg = I.config()
        cfg["unknown_future_key"] = 1  # a later version adds config keys; data must survive
        I.save_config(cfg)
        self.assertEqual(I.config()["installation_id"], cfg["installation_id"])
        self.assertAlmostEqual(sum(I.stats(D(2026, 12, 21))["lifetime"].values()), 100)

    def test_negative_savings_preserved(self):
        I.add_saving("neg", "2026-12-01", "2026-12-08", 10, 15, 1, "verified", "modeled")
        self.assertAlmostEqual(I.stats(D(2026, 12, 21))["lifetime"][("verified", "modeled")], -6)

    def test_missing_baseline_reports_no_savings(self):
        I.ingest_ledger(self.ledger([{"kind": "settle", "id": "c", "ts": 1797800000, "in": 10, "out": 1, "usd": 1}]))
        res = I.stats(D(2026, 12, 21))
        self.assertEqual(res["receipts"]["saving"], 0)
        self.assertIn("none recorded yet", I.render_stats(res))

    def test_overhead_subtracted_once(self):
        s = I.add_saving("o", "2026-12-01", "2026-12-02", 100, 50, 5, "verified", "modeled")
        self.assertEqual(s["net_usd"], 45)

    def test_annualization(self):
        I.add_saving("a", "2026-12-07", "2026-12-14", 1010, 10, 0, "verified", "modeled")
        r, cov = I.asrr([x for x in I.load_receipts().values()], D(2026, 12, 14), 7)
        self.assertEqual(cov, 7)
        self.assertAlmostEqual(r[("verified", "modeled")], 1000 / 7 * 365, places=2)  # about 52,143
        I.add_saving("b", "2026-12-14", "2026-12-21", 1210, 10, 0, "verified", "modeled")
        r, cov = I.asrr(list(I.load_receipts().values()), D(2026, 12, 21), 14)
        self.assertAlmostEqual(r[("verified", "modeled")], 2200 / 14 * 365, places=2)  # about 57,357
        self.assertAlmostEqual(I.stats(D(2026, 12, 21))["lifetime"][("verified", "modeled")], 2200)  # not 2200 + ASRR

    def test_money_kinds_never_combined(self):
        I.add_saving("x", "2026-12-01", "2026-12-02", 5, 0, 0, "verified", "actual")
        I.add_saving("y", "2026-12-01", "2026-12-02", 7, 0, 0, "verified", "subscription")
        self.assertEqual(set(I.stats(D(2026, 12, 21))["lifetime"]), {("verified", "actual"), ("verified", "subscription")})

    def test_baseline_ratio_off_by_default_then_estimated(self):
        I.ingest_ledger(self.ledger([{"kind": "settle", "id": "d", "ts": 1797800000, "in": 10, "out": 1, "usd": 0.55}]))
        self.assertEqual(I.apply_baseline_ratio(), 0)
        c = I.config(); c["baseline"] = {"reduction": 0.45, "version": "repl-r1"}; I.save_config(c)
        I.apply_baseline_ratio(); I.apply_baseline_ratio()  # idempotent
        sav = [r for r in I.load_receipts().values() if r["kind"] == "saving"]
        self.assertEqual(len(sav), 1)
        self.assertEqual(sav[0]["class"], "estimated")
        self.assertAlmostEqual(sav[0]["net_usd"], 0.45, places=4)


class Reporting(Home):
    def test_opt_out_by_default_and_preview_lists_fields(self):
        self.assertEqual(I.config()["consent"], "private")
        self.weekly_saving(0, 100)
        txt = I.preview(I.build_report("once", D(2026, 12, 21)))
        self.assertIn("Never sent", txt)

    def test_no_transmission_without_endpoint(self):
        self.weekly_saving(0, 100)
        out = I.submit(I.build_report("once", D(2026, 12, 21)), transport=None)
        self.assertEqual(out["status"], "queued")
        self.assertTrue(pathlib.Path(out["path"]).exists())

    def test_duplicate_submission_and_retry_after_success(self):
        self.weekly_saving(0, 100)
        rep = I.build_report("once", D(2026, 12, 21))
        self.assertEqual(I.submit(rep, self.ack())["status"], "submitted")
        self.assertTrue(self.store.ingest(rep, D(2026, 12, 21))["duplicate"])  # network retry of the same report
        self.assertIsNone(I.build_report("once", D(2026, 12, 21)))  # nothing new
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 21))["headline_usd"], 100)

    def test_weekly_then_monthly_overlap_counts_once(self):
        for w, v in enumerate((1000, 1200, 1100, 1500)):
            self.weekly_saving(w, v)
            I.submit(I.build_report("once", D(2026, 11, 2) + dt.timedelta(weeks=w + 1)), self.ack())
        # a monthly report regenerated over the same weeks from a fresh outbox state carries the same receipt ids
        I._atomic_write(I.home() / "submitted.json", json.dumps({"receipts": {}, "last_end": None}))
        rep = I.build_report("monthly", D(2026, 12, 21))
        rep["report_id"] += "-monthly"
        self.store.ingest(rep, D(2026, 12, 21))
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 21))["headline_usd"], 4800)

    def test_cadence_change_keeps_receipt_identity(self):
        a = self.weekly_saving(0, 100)
        b = self.weekly_saving(0, 100)
        self.assertEqual(a["receipt_id"], b["receipt_id"])
        self.assertEqual(len(I.load_receipts()), 1)

    def test_correction_supersedes_not_adds(self):
        self.weekly_saving(0, 100)
        I.submit(I.build_report("once", D(2026, 12, 21)), self.ack())
        self.weekly_saving(0, 60)  # corrected baseline: same receipt, new revision
        rep = I.build_report("once", D(2026, 12, 21))
        self.assertEqual(len(rep["items"]), 1)
        self.assertEqual(rep["items"][0]["revision"], 2)
        I.submit(rep, self.ack())
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 21))["headline_usd"], 60)

    def test_withdrawal_and_user_deletion_reduce_totals(self):
        a = self.weekly_saving(0, 100)
        self.weekly_saving(1, 50)
        I.submit(I.build_report("once", D(2026, 12, 21)), self.ack())
        I.withdraw(a["receipt_id"], "duplicate")
        I.submit(I.build_report("once", D(2026, 12, 21)), self.ack())
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 21))["headline_usd"], 50)
        with self.assertRaises(C.Rejected):
            self.store.delete_identity(I.config()["installation_id"], "wrong")
        self.store.delete_identity(I.config()["installation_id"], I.auth_proof(I.config()))
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 21))["headline_usd"], 0)

    def test_unauthorized_modification_rejected(self):
        self.weekly_saving(0, 100)
        rep = I.build_report("once", D(2026, 12, 21))
        I.submit(rep, self.ack())
        forged = dict(rep, auth="0" * 64, revision=2)
        with self.assertRaises(C.Rejected):
            self.store.ingest(forged, D(2026, 12, 21))

    def test_replay_with_altered_content_rejected(self):
        self.weekly_saving(0, 100)
        rep = I.build_report("once", D(2026, 12, 21))
        I.submit(rep, self.ack())
        tampered = json.loads(json.dumps(rep))
        tampered["items"][0]["net_usd"] = 1e6
        with self.assertRaises(C.Rejected):
            self.store.ingest(tampered, D(2026, 12, 21))

    def test_net_consistency_checked(self):
        self.weekly_saving(0, 100)
        rep = I.build_report("once", D(2026, 12, 21))
        rep["items"][0]["net_usd"] = 500
        with self.assertRaises(C.Rejected):
            self.store.ingest(rep, D(2026, 12, 21))

    def test_offline_queue_then_flush(self):
        self.weekly_saving(0, 100)
        rep = I.build_report("once", D(2026, 12, 21))
        out = I.submit(rep, lambda r: {"ok": False, "error": "offline"})
        self.assertEqual(out["status"], "queued")
        self.assertIsNotNone(I.build_report("once", D(2026, 12, 21)))  # still unreported
        I.submit(json.loads(pathlib.Path(out["path"]).read_text()), self.ack())
        self.assertIsNone(I.build_report("once", D(2026, 12, 21)))

    def test_recurring_due_only_with_standing_consent(self):
        self.weekly_saving(0, 100)
        self.assertFalse(I.due(D(2026, 12, 21)))
        I.set_consent("weekly")
        self.assertTrue(I.due(D(2026, 12, 21)))
        I.set_consent("once")  # a one-time approval never becomes standing consent
        self.assertEqual(I.config()["consent"], "private")


class Community(Home):
    def rep(self, inst, items, auth="a" * 64, reporter=None, org=None, cadence="weekly", rid="r", rev=1, manual=None):
        p0 = min([i["period"][0] for i in items] + ([manual["period"][0]] if manual else []))
        p1 = max([i["period"][1] for i in items] + ([manual["period"][1]] if manual else []))
        return {"schema": I.SCHEMA, "report_id": rid, "revision": rev, "installation_id": inst, "reporter_id": reporter, "org_id": org,
                "auth": auth, "period": [p0, p1], "cadence": cadence, "items": items, "withdrawn": [], "manual": manual}

    def item(self, rid, net, start="2026-12-07", end="2026-12-14", cls="verified", money="modeled"):
        return {"receipt_id": rid, "revision": 1, "period": [start, end], "baseline_usd": net + 1, "actual_usd": 1, "overhead_usd": 0,
                "net_usd": net, "class": cls, "money": money, "boundary": "taskrail_worker"}

    def test_multiple_machines_independent_work_adds(self):
        self.store.ingest(self.rep("laptop", [self.item("x1", 500)], auth="1" * 64, rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("server", [self.item("x2", 700)], auth="2" * 64, rid="b"), D(2026, 12, 15))
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 15))["headline_usd"], 1200)

    def test_same_receipt_from_two_machines_counts_once(self):
        self.store.ingest(self.rep("laptop", [self.item("x1", 500)], auth="1" * 64, rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("server", [self.item("x1", 500)], auth="2" * 64, rid="b"), D(2026, 12, 15))
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 15))["headline_usd"], 500)

    def test_conflicting_receipts_flagged_not_added(self):
        self.store.ingest(self.rep("laptop", [self.item("x1", 500)], auth="1" * 64, rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("server", [self.item("x1", 900)], auth="2" * 64, rid="b"), D(2026, 12, 15))
        m = self.store.metrics(D(2026, 12, 15))
        self.assertAlmostEqual(m["headline_usd"], 500)
        self.assertEqual(m["flags"], 1)

    def test_org_and_individual_overlap(self):
        self.store.ingest(self.rep("emp1", [self.item("e1", 100)], auth="1" * 64, rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("orgbox", [self.item("e1", 100), self.item("e2", 300)], auth="9" * 64, org="acme", rid="b"), D(2026, 12, 15))
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 15))["headline_usd"], 400)

    def test_parent_and_worker_boundaries_not_both_added(self):
        # worker-only and end-to-end savings of the SAME activity must share one receipt id; the second is a revision, not an addition
        w = self.item("job7", 40)
        e2e = dict(self.item("job7", 30), revision=2, boundary="workflow")
        self.store.ingest(self.rep("i", [w], rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("i", [e2e], rid="b"), D(2026, 12, 15))
        self.assertAlmostEqual(self.store.metrics(D(2026, 12, 15))["headline_usd"], 30)

    def test_identity_restoration_on_new_machine(self):
        self.store.ingest(self.rep("old", [self.item("y1", 10)], auth="5" * 64, reporter="rep_1", rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("new", [self.item("y2", 20)], auth="5" * 64, reporter="rep_1", rid="b"), D(2026, 12, 15))
        self.assertEqual(self.store.ids["rep_1"]["installs"], ["old", "new"])
        with self.assertRaises(C.Rejected):
            self.store.ingest(self.rep("thief", [self.item("y3", 99)], auth="6" * 64, reporter="rep_1", rid="c"), D(2026, 12, 15))

    def test_manual_reports_separate_and_overlap_flagged(self):
        m1 = I.manual_entry("2026-12-01", "2026-12-08", 300, "modeled", "estimate")
        m2 = I.manual_entry("2026-12-05", "2026-12-12", 300, "modeled", "estimate")
        self.assertAlmostEqual(m1["asrr_usd"], 300 / 7 * 365, places=1)
        self.store.ingest(self.rep("i", [], rid="a", manual=m1), D(2026, 12, 15))
        self.store.ingest(self.rep("i", [], rid="b", manual=m2), D(2026, 12, 15))
        m = self.store.metrics(D(2026, 12, 15))
        self.assertEqual(m["headline_usd"], 0)
        self.assertAlmostEqual(m["manual_unverified_usd"], 300)
        self.assertEqual(m["flags"], 1)

    def test_manual_items_cannot_pose_as_receipts(self):
        with self.assertRaises(C.Rejected):
            self.store.ingest(self.rep("i", [self.item("z", 5, cls="manual")]), D(2026, 12, 15))

    def test_anomalous_report_held(self):
        self.store.ingest(self.rep("i", [self.item("big", 10_000_000)]), D(2026, 12, 15))
        m = self.store.metrics(D(2026, 12, 15))
        self.assertEqual((m["headline_usd"], m["held_for_review"]), (0, 1))

    def test_rate_limit(self):
        for k in range(C.RATE_LIMIT_PER_DAY):
            self.store.ingest(self.rep("i", [self.item(f"k{k}", 1)], rid=f"r{k}"), D(2026, 12, 15))
        with self.assertRaises(C.Rejected):
            self.store.ingest(self.rep("i", [self.item("over", 1)], rid="over"), D(2026, 12, 15))

    def test_inactivity_and_reactivation(self):
        self.store.ingest(self.rep("i", [self.item("a", 70)], rid="a"), D(2026, 12, 15))
        self.assertEqual(self.store.status("i", D(2026, 12, 20)), "active")
        self.assertEqual(self.store.status("i", D(2027, 1, 5)), "stale")
        self.assertEqual(self.store.status("i", D(2027, 3, 1)), "inactive")
        m = self.store.metrics(D(2027, 3, 1))
        self.assertEqual(m["active_asrr_usd"], 0)
        self.assertAlmostEqual(m["headline_usd"], 70)  # history kept
        self.store.ingest(self.rep("i", [self.item("b", 70, "2027-02-22", "2027-03-01")], rid="b"), D(2027, 3, 1))
        self.assertEqual(self.store.status("i", D(2027, 3, 1)), "active")
        self.assertGreater(self.store.metrics(D(2027, 3, 1))["active_asrr_usd"], 0)

    def test_forecast_bounded_and_snapshotted(self):
        self.store.ingest(self.rep("i", [self.item("a", 1000)], rid="a"), D(2026, 12, 15))
        fc = self.store.forecast(D(2026, 12, 15))
        s = fc["scenarios"]
        self.assertLess(s["conservative"]["projected_cumulative_2030"], s["base"]["projected_cumulative_2030"])
        self.assertLess(s["base"]["projected_cumulative_2030"], s["aggressive"]["projected_cumulative_2030"])
        self.assertLess(s["aggressive"]["projected_cumulative_2030"], 1e9)  # no runaway exponential from one week
        self.assertEqual(len(fc["history"]), 1)
        self.store.forecast(D(2026, 12, 15))
        self.assertEqual(len(self.store.snapshots), 1)
        html = C.dashboard_html(fc)
        self.assertIn("not a result", html)
        self.assertIn("Road to $200 million", C.readme_summary(fc))


    def test_configurable_deadline(self):
        self.store.ingest(self.rep("i", [self.item("a", 1000)], rid="a"), D(2026, 12, 15))
        fc = self.store.forecast(D(2026, 12, 15), store_snapshot=False, target_usd=1e6, target_date=D(2028, 6, 30))
        self.assertEqual(fc["metrics"]["target_date"], "2028-06-30")
        self.assertIn("2028-06-30", C.dashboard_html(fc))

    def test_payload_privacy(self):
        with mock.patch.dict(os.environ, {"USERNAME": "privuser", "COMPUTERNAME": "privhost"}):
            I.add_saving("C:/Users/privuser/secret-repo/job|1", "2026-12-01", "2026-12-08", 20, 10, 0, "verified", "modeled",
                         method="matched comparison", workflow="C:/Users/privuser/secret-repo")
            rep = json.dumps(I.build_report("once", D(2026, 12, 21)))
        for leak in ("privuser", "privhost", "secret-repo", "C:/", I.config().get("install_secret") or "zz-none"):
            self.assertNotIn(leak, rep)


if __name__ == "__main__":
    unittest.main()


class SeparationAndFounder(Home):
    rep, item = Community.rep, Community.item

    def test_actual_and_modeled_for_same_activity_not_double_counted(self):
        I.add_saving("job42", "2026-12-07", "2026-12-14", 100, 40, money="modeled")
        I.add_saving("job42", "2026-12-07", "2026-12-14", 90, 40, money="actual")  # the same activity re-measured as cash
        live = [r for r in I.load_receipts().values() if r["kind"] == "saving"]
        self.assertEqual(len(live), 1)
        self.assertEqual((live[0]["money"], live[0]["net_usd"]), ("actual", 50))

    def test_subscription_and_manual_kept_out_of_headline(self):
        self.store.ingest(self.rep("i", [self.item("a1", 100), self.item("s1", 900, money="subscription")], rid="a",
                                   manual={"period": ["2026-12-07", "2026-12-14"], "net_usd": 5000, "money": "actual"}), D(2026, 12, 15))
        m = self.store.metrics(D(2026, 12, 15))
        self.assertEqual((m["headline_usd"], m["subscription_usd"], m["manual_unverified_usd"]), (100, 900, 5000))
        self.assertIn("API list-price equivalent", C.readme_summary(self.store.forecast(D(2026, 12, 15), store_snapshot=False)))

    def test_founder_report_contents(self):
        self.store.ingest(self.rep("i", [self.item("a1", 700), self.item("n1", -50)], rid="a"), D(2026, 12, 15))
        self.store.ingest(self.rep("i", [dict(self.item("a1", 650), revision=2)], rid="b"), D(2026, 12, 16))
        md = C.founder_report(self.store, D(2026, 12, 16))
        self.assertIn("Net new ASRR this week | n/a", md)
        later = C.founder_report(self.store, D(2026, 12, 23))
        self.assertIn("vs snapshot of 2026-12-16", later)
        for s in ("Cumulative (headline) | $600", "Last 7 days", "Last 30 days", "ASRR", "Net new ASRR", "Reporting installations: 1",
                  "verified/modeled: 2 receipt(s)", "Corrected receipts (revision > 1): 1", "Negative-savings receipts: 1, total -$50.00",
                  "Forecast toward", "conservative", "Nothing was sent"):
            self.assertIn(s, md)

    def test_founder_report_empty_store_is_honest(self):
        md = C.founder_report(self.store, D(2026, 12, 16))
        self.assertIn("$0", md)
        self.assertIn("no receipts yet", md)

    def test_founder_cli_writes_file_offline(self):
        import tempfile, pathlib
        out = pathlib.Path(tempfile.mkdtemp()) / "founder.md"
        self.assertEqual(C.main(["founder", "--store", str(self.store.path), "--out", str(out), "--today", "2026-12-16"]), 0)
        self.assertTrue(out.read_text(encoding="utf-8").startswith("# TaskRail weekly impact report"))


class HomeIsolation(unittest.TestCase):
    def test_taskrail_home_isolates_the_impact_store(self):
        # regression: TASKRAIL_HOME alone used to leave the impact store in the real ~/.taskrail/impact
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"TASKRAIL_HOME": d}, clear=False):
            os.environ.pop("TASKRAIL_IMPACT_HOME", None)
            self.assertEqual(I.home(), pathlib.Path(d) / "impact")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"TASKRAIL_HOME": d, "TASKRAIL_IMPACT_HOME": d + "/x"}):
            self.assertEqual(I.home(), pathlib.Path(d + "/x"))
