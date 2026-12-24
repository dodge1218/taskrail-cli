"""Resource accounting: integrity first. Every case here is a way totals could silently go wrong."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from taskrail import codexpro, resources as R, routing

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 19, 18, 0, tzinfo=UTC)


def write_lines(path, rows, raw_tail=""):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
        fh.write(raw_tail)


def claude_msg(mid, ts, model="claude-opus-5-5", i=10, o=20, cr=100, cw=5):
    return {"type": "assistant", "timestamp": ts, "uuid": "u-" + mid,
            "message": {"id": mid, "model": model, "usage": {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}}


def codex_events(session, totals, plan="plus", used=25.0, resets=1798059380, ts="2026-12-19T10:00:00Z"):
    rows = [{"type": "session_meta", "payload": {"id": session}}]
    cum = 0
    for t in totals:
        cum += t
        rows.append({"type": "event_msg", "timestamp": ts, "payload": {"type": "token_count", "info": {
            "total_token_usage": {"total_tokens": cum, "input_tokens": cum, "cached_input_tokens": 0, "output_tokens": 0},
            "last_token_usage": {"input_tokens": t - 5, "cached_input_tokens": 2, "output_tokens": 5, "total_tokens": t}},
            "rate_limits": {"plan_type": plan, "primary": {"used_percent": 3.0, "window_minutes": 300, "resets_at": 1797712843},
                            "secondary": {"used_percent": used, "window_minutes": 10080, "resets_at": resets}}}})
    return rows


def allowance(eid, account, pct, resets, ts=None):
    return {"schema": 1, "eid": eid, "kind": "allowance", "ts": R.iso(ts or NOW), "account": account, "source": "codex_session", "window": "weekly",
            "window_minutes": 10080, "used_pct": pct, "resets_at": R.iso(resets), "quality": "observed"}


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.tmp = Path(self._t.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.cfg = {"priority": ["free", "subscription:codex_pro", "subscription", "promo", "metered"], "accounts": {"claude_code": {"mechanism": "subscription", "provider": "anthropic", "fee_usd_month": 100},
                                 "codex_pro": {"mechanism": "subscription", "provider": "openai", "fee_usd_month": 200, "tiers": ["mid", "heavy"]},
                                 "oai_paid": {"mechanism": "metered", "provider": "openai"}, "oai_free": {"mechanism": "free"},
                                 "promo": {"mechanism": "promo", "expiring_days": 14}}}
        (self.home / "resources.json").write_text(json.dumps(self.cfg))
        self.store = R.Store(self.home)
        self.prices = R.load_prices(self.cfg, self.home)

    def summary(self, **kw):
        kw.setdefault("now", NOW)
        kw.setdefault("window", "rolling7")
        return R.summarize(self.home, **kw)

    def claude_dir(self):
        return self.tmp / "claude"


class Idempotence(Base):
    def test_reingesting_the_same_transcript_adds_nothing(self):
        write_lines(self.claude_dir() / "proj" / "s1.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z"), claude_msg("m2", "2026-12-18T10:01:00Z")])
        a = self.store.append_new(R.ingest_claude(self.cfg, self.prices, self.claude_dir()))
        b = self.store.append_new(R.ingest_claude(self.cfg, self.prices, self.claude_dir()))
        self.assertEqual((a["added"], b["added"], b["duplicate"]), (2, 0, 2))
        self.assertEqual(self.summary()["accounts"]["claude_code"]["totals"]["n"], 2)

    def test_an_event_stored_twice_counts_once(self):   # two imports that could not get the lock in time
        write_lines(self.claude_dir() / "proj" / "s1.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z"), claude_msg("m2", "2026-12-18T10:01:00Z")])
        self.store.append_new(R.ingest_claude(self.cfg, self.prices, self.claude_dir()))
        data = Path(self.store.path).read_bytes()
        Path(self.store.path).write_bytes(data + data)
        self.assertEqual(self.summary()["accounts"]["claude_code"]["totals"]["n"], 2)

    def test_resumed_and_compacted_sessions_replaying_message_ids_count_once(self):
        d = self.claude_dir() / "proj"
        write_lines(d / "orig.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z"), claude_msg("m2", "2026-12-18T10:01:00Z")])
        write_lines(d / "resumed.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z"), claude_msg("m2", "2026-12-18T10:01:00Z"), claude_msg("m3", "2026-12-18T11:00:00Z")])
        self.assertEqual(len(R.ingest_claude(self.cfg, self.prices, self.claude_dir())), 3)

    def test_subagent_transcript_links_to_its_parent_session(self):
        d = self.claude_dir() / "proj"
        write_lines(d / "sess1.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z")])
        write_lines(d / "sess1" / "subagents" / "agent-x.jsonl", [claude_msg("s1", "2026-12-18T10:02:00Z")])
        rows = {r["native"]: r for r in R.ingest_claude(self.cfg, self.prices, self.claude_dir())}
        self.assertEqual((rows["s1"]["session"], rows["s1"]["parent"]), ("sess1", "sess1"))

    def test_interrupted_session_partial_last_line_is_skipped_then_picked_up(self):
        p = self.claude_dir() / "proj" / "s.jsonl"
        write_lines(p, [claude_msg("m1", "2026-12-18T10:00:00Z")], raw_tail='{"type": "assistant", "message": {"id": "m2", "usage": {"inp')
        self.assertEqual(len(R.ingest_claude(self.cfg, self.prices, self.claude_dir())), 1)
        write_lines(p, [claude_msg("m1", "2026-12-18T10:00:00Z"), claude_msg("m2", "2026-12-18T10:01:00Z")])
        self.store.append_new(R.ingest_claude(self.cfg, self.prices, self.claude_dir()))
        self.assertEqual(self.summary()["accounts"]["claude_code"]["totals"]["n"], 2)


class Concurrency(Base):
    def test_concurrent_workers_appending_overlapping_rows_never_double_count(self):
        rows = [R.usage_row(source="t", native=f"n{i}", ts="2026-12-18T10:00:00Z", account="oai_paid", model="m", tokens={"in": 1, "out": 1, "cr": 0, "cw": 0},
                            mechanism="metered", usd_metered=0.01) for i in range(40)]

        def work(k):
            self.store.append_new(rows[k * 5:k * 5 + 25])  # heavy overlap between workers

        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            list(ex.map(work, range(8)))
        events, issues = self.store.load()
        ids = [e["eid"] for e in events if e["kind"] == "usage"]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), len({r["eid"] for k in range(8) for r in rows[k * 5:k * 5 + 25]}))
        self.assertEqual(issues["malformed"], [])

    def test_many_threads_ingesting_the_same_source_race_to_one_copy(self):
        write_lines(self.claude_dir() / "p" / "s.jsonl", [claude_msg(f"m{i}", "2026-12-18T10:00:00Z") for i in range(30)])
        rows = R.ingest_claude(self.cfg, self.prices, self.claude_dir())
        ts = [threading.Thread(target=lambda: self.store.append_new(rows)) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(self.summary()["accounts"]["claude_code"]["totals"]["n"], 30)


class Duplicates(Base):
    def _receipt(self, name, session="", tokens=1000, account="codex_pro"):
        p = self.tmp / "receipts"
        p.mkdir(exist_ok=True)
        (p / name).write_text(json.dumps({"tokens": tokens, "input": tokens - 100, "cached": 0, "output": 100, "source": "codex", "session": session, "account": account}))
        return p

    def test_duplicate_receipt_file_is_one_record(self):
        d = self._receipt("a.json")
        (d / "copy.json").write_text((d / "a.json").read_text())
        out = self.store.append_new(R.ingest_receipts(self.cfg, self.prices, d))
        self.assertEqual((out["added"], out["duplicate"]), (1, 1))

    def test_receipt_covering_a_native_session_is_shadowed_and_listed(self):
        cfg = {"accounts": {**self.cfg["accounts"], "codex:plus": {"mechanism": "subscription"}}}
        write_lines(self.tmp / "cx" / "2026" / "rollout.jsonl", codex_events("S-1", [100, 100]))
        self.store.append_new(R.ingest_codex(cfg, self.prices, self.tmp / "cx"))
        self.store.append_new(R.ingest_receipts(cfg, self.prices, self._receipt("r.json", session="S-1", tokens=200, account="codex:plus")))
        s = R.summarize(self.home, window=None, now=NOW)
        self.assertEqual(len(s["audit"]["shadowed"]), 1)
        self.assertEqual(sum(a["totals"]["processed"] for a in s["accounts"].values()), 200)  # counted once, from the native record

    def test_lookalike_receipt_without_session_is_flagged_not_removed(self):
        write_lines(self.tmp / "cx" / "rollout.jsonl", codex_events("S-2", [500]))
        rows = R.ingest_codex(self.cfg, self.prices, self.tmp / "cx")
        rows += R.ingest_receipts(self.cfg, self.prices, self._receipt("r2.json", tokens=500, account="codex:plus"), account="codex:plus")
        self.store.append_new(rows)
        s = R.summarize(self.home, window=None, now=NOW)
        self.assertTrue(s["audit"]["possible_duplicates"])
        self.assertEqual(s["accounts"]["codex:plus"]["totals"]["n"], 2)  # both still counted
        self.assertTrue(any("possible double count" in r for r in s["quality"]["reasons"]))
        self.assertEqual(s["quality"]["status"], "partial")


class Malformed(Base):
    def test_malformed_and_invalid_records_are_preserved_counted_and_excluded(self):
        good = R.usage_row(source="t", native="g", ts="2026-12-18T10:00:00Z", account="oai_paid", model="m", tokens={"in": 5, "out": 5, "cr": 0, "cw": 0}, mechanism="metered", usd_metered=0.5)
        self.store.append_new([good])
        with open(self.store.path, "a", encoding="utf-8") as fh:
            fh.write("{this is not json\n")
        out = self.store.append_new([dict(good, eid="bad1", tokens={"in": -1, "out": 0, "cr": 0, "cw": 0}), dict(good, eid="bad2", usd_metered="lots")])
        self.assertEqual(out["invalid"], 2)
        s = self.summary()
        self.assertEqual(s["accounts"]["oai_paid"]["totals"]["usd_metered"], 0.5)
        self.assertEqual((s["audit"]["malformed_lines"], s["audit"]["invalid_rows"]), (1, 2))
        self.assertEqual(s["quality"]["status"], "partial")
        self.assertIn("bad2", self.store.invalid_path.read_text())  # preserved, not discarded
        self.assertTrue(Path(str(self.store.path) + ".quarantine.jsonl").exists())

    def test_ledger_with_malformed_line_is_reported_not_swallowed(self):
        led = self.tmp / "spend.jsonl"
        write_lines(led, [{"kind": "settle", "id": "a", "account": "oai_paid", "model": "m", "ts": "2026-12-18T10:00:00Z", "in": 10, "cached": 0, "out": 1, "usd": 0.2}, "garbage"])
        rows, bad = R.ingest_ledger(self.cfg, self.prices, led)
        self.assertEqual((len(rows), len(bad)), (1, 1))

    def test_validation_rejects_negative_nan_and_unknown(self):
        base = R.usage_row(source="t", native="x", ts="2026-12-18T10:00:00Z", account="a", model="m", tokens={"in": 1, "out": 1, "cr": 0, "cw": 0}, mechanism="metered")
        self.assertEqual(R.validate(base), [])
        self.assertTrue(R.validate(dict(base, usd_metered=float("nan"))))
        self.assertTrue(R.validate(dict(base, ts="not a time")))
        self.assertTrue(R.validate({"kind": "weird", "eid": "x"}))


class MissingTelemetry(Base):
    def _one(self, **kw):
        write_lines(self.claude_dir() / "p" / "s.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z", **kw)])
        self.store.append_new(R.ingest_claude(self.cfg, self.prices, self.claude_dir()))

    def test_subscription_allowance_is_unavailable_never_invented(self):
        self._one()
        a = self.summary()["accounts"]["claude_code"]
        self.assertEqual(a["allowance"]["status"], "unavailable")
        self.assertNotIn("used_pct", a["allowance"])
        txt = R.footer(self.summary())
        self.assertIn("unavailable (no provider telemetry)", txt)
        self.assertNotRegex(txt, r"Weekly allowance used:\s+\d")

    def test_owner_statement_is_labelled_reported_with_a_bound_not_a_measurement(self):
        self.cfg["accounts"]["claude_code"]["reported_allowance"] = {"used_pct_max": 20}
        (self.home / "resources.json").write_text(json.dumps(self.cfg))
        a = self.summary()["accounts"]["claude_code"]["allowance"]
        self.assertEqual((a["status"], a["used_pct_upper_bound"]), ("reported", 20))
        self.assertIn("reported by owner, not telemetry", R.footer(self.summary()))

    def test_unknown_model_price_makes_reference_value_unavailable_not_zero(self):
        self._one(model="mystery-model")
        t = self.summary()["accounts"]["claude_code"]["totals"]
        self.assertIsNone(t["ref_usd"])
        self.assertEqual(t["q"]["ref_usd"], "unavailable")

    def test_partially_priced_total_is_marked_lower_bound(self):
        write_lines(self.claude_dir() / "p" / "s.jsonl", [claude_msg("m1", "2026-12-18T10:00:00Z"), claude_msg("m2", "2026-12-18T10:01:00Z", model="mystery")])
        self.store.append_new(R.ingest_claude(self.cfg, self.prices, self.claude_dir()))
        t = self.summary()["accounts"]["claude_code"]["totals"]
        self.assertGreater(t["ref_usd"], 0)
        self.assertEqual(t["q"]["ref_usd"], "estimated")  # a sum with missing parts is not exact


class CodexTelemetry(Base):
    def test_codex_distinct_totals_become_calls_and_plus_is_not_booked_to_pro(self):
        write_lines(self.tmp / "cx" / "r.jsonl", codex_events("S-9", [100, 100, 100]) + codex_events("S-9", [100])[1:2])  # a repeated cumulative total is one call
        rows = R.ingest_codex(self.cfg, self.prices, self.tmp / "cx")
        usage = [r for r in rows if r["kind"] == "usage"]
        self.assertEqual(len(usage), 3)
        self.assertEqual({r["account"] for r in rows}, {"codex:plus"})
        self.assertEqual(usage[0]["tokens"], {"in": 93, "out": 5, "cr": 2, "cw": 0})  # cached split out of input

    def test_pro_plan_maps_to_the_pro_account_and_records_observed_allowance(self):
        write_lines(self.tmp / "cx" / "r.jsonl", codex_events("S-pro", [100], plan="pro", used=18.4, resets=int(NOW.timestamp()) + 3 * 86400))
        self.store.append_new(R.ingest_codex(self.cfg, self.prices, self.tmp / "cx"))
        a = self.summary()["accounts"]["codex_pro"]["allowance"]
        self.assertEqual((a["status"], a["used_pct"], a["left_pct"]), ("observed", 18.4, 81.6))
        self.assertIn("Weekly allowance used:   18.4%", R.footer(self.summary()))

    def test_provider_reset_makes_the_observation_stale_not_current(self):
        write_lines(self.tmp / "cx" / "r.jsonl", codex_events("S-old", [100], plan="pro", used=90.0, resets=int(NOW.timestamp()) - 3600))
        self.store.append_new(R.ingest_codex(self.cfg, self.prices, self.tmp / "cx"))
        a = self.summary()["accounts"]["codex_pro"]["allowance"]
        self.assertEqual(a["status"], "stale")
        self.assertNotIn("left_pct", a)
        self.assertTrue(R.Economics(self.home, now=NOW).lane("codex_pro")["usable"])  # an old window says nothing about the new one

    def test_windows_follow_each_providers_own_reset(self):
        write_lines(self.tmp / "cx" / "r.jsonl", codex_events("S-w", [100], plan="pro", resets=int(NOW.timestamp()) + 3 * 86400))
        self.store.append_new(R.ingest_codex(self.cfg, self.prices, self.tmp / "cx"))
        events, _ = self.store.load()
        s, e, basis = R.window_bounds("provider", NOW, self.cfg, "codex_pro", events)
        self.assertEqual((basis, (e - s).days, e), ("observed", 7, NOW + dt.timedelta(days=3)))
        self.assertEqual(R.window_bounds("provider", NOW, self.cfg, "claude_code", events), (None, None, "unavailable"))  # nothing assumed
        s2, _, b2 = R.window_bounds("provider", NOW, {"accounts": {"claude_code": {"weekly_reset": {"weekday": "wed", "time": "09:00"}}}}, "claude_code", [])
        self.assertEqual((b2, s2.strftime("%a %H:%M")), ("estimated", "Wed 09:00"))  # a configured rule is labelled estimated

    def test_calendar_rolling_billing_windows(self):
        s, e, _ = R.window_bounds("calendar", NOW)
        self.assertEqual((s.weekday(), (e - s).days), (0, 7))
        s, e, _ = R.window_bounds("rolling7", NOW)
        self.assertEqual(e - s, dt.timedelta(days=7))
        s, e, b = R.window_bounds("billing", NOW, {"accounts": {"a": {"billing_anchor_day": 15}}}, "a")
        self.assertEqual((s.day, s.month, e.month, b), (15, 12, 1, "calculated"))
        self.assertEqual(R.window_bounds("billing", NOW, {"accounts": {"a": {}}}, "a")[2], "unavailable")


class EconomicsTests(Base):
    LANES = ["oai_free", "codex_pro", "claude_code", "promo", "oai_paid"]

    def rank(self, now=NOW, **kw):
        return R.Economics(self.home, now=now).rank(self.LANES, **kw)

    def test_default_priority_and_metered_needs_explicit_permission(self):
        ok, refused = self.rank()
        self.assertEqual([l["name"] for l in ok], ["oai_free", "codex_pro", "claude_code", "promo"])
        self.assertEqual([n for n, _ in refused], ["oai_paid"])
        self.assertIn("no silent fall-through", refused[0][1])
        self.assertEqual(self.rank(allow_metered=True)[0][-1]["name"], "oai_paid")

    def test_subscription_exhaustion_excludes_the_lane_and_nothing_falls_to_metered(self):
        self.store.append_new([allowance("x1", "codex_pro", 99.5, NOW + dt.timedelta(days=2))])
        ok, refused = self.rank()
        self.assertNotIn("codex_pro", [l["name"] for l in ok])
        self.assertIn("exhausted", dict(refused)["codex_pro"])
        self.assertNotIn("oai_paid", [l["name"] for l in ok])

    def test_surplus_capacity_rises_and_scarce_capacity_drops_below_promo(self):
        self.store.append_new([allowance("s1", "codex_pro", 20.0, NOW + dt.timedelta(days=2))])  # 80% left, 2 of 7 days to reset
        econ = R.Economics(self.home, now=NOW)
        e = econ.lane("codex_pro")
        self.assertTrue(any("perishable surplus" in r for r in e["reasons"]))
        self.assertGreater(e["score"], econ.lane("claude_code")["score"])
        self.store.append_new([allowance("s2", "codex_pro", 93.0, NOW + dt.timedelta(days=6))])  # a newer window, 7% left with most of the week ahead
        econ2 = R.Economics(self.home, now=NOW)
        e2 = econ2.lane("codex_pro")
        self.assertTrue(any("scarce" in r for r in e2["reasons"]))
        self.assertLess(e2["score"], econ2.lane("promo")["score"])

    def test_expiring_promo_credits_rise_and_expired_ones_are_unusable(self):
        self.store.append_new([{"schema": 1, "eid": "g1", "kind": "credit", "type": "grant", "ts": R.iso(NOW), "account": "promo", "usd": 100.0, "expires": R.iso(NOW + dt.timedelta(days=5))}])
        econ = R.Economics(self.home, now=NOW)
        self.assertTrue(any("expire" in r for r in econ.lane("promo")["reasons"]))
        self.assertGreater(econ.lane("promo")["score"], econ.lane("claude_code")["score"])
        self.assertFalse(R.Economics(self.home, now=NOW + dt.timedelta(days=6)).lane("promo")["usable"])

    def test_tier_suitability_filters_lanes(self):
        _, refused = R.Economics(self.home, now=NOW).rank(["codex_pro", "claude_code"], tier="cheap")
        self.assertIn(("codex_pro", "does not serve tier cheap"), refused)

    def test_economic_routing_is_opt_in_and_orders_router_candidates(self):
        base = {"policy": {"mid": ["oai_paid", "claude_code", "codex_pro"]}, "accounts": {"oai_paid": {}, "claude_code": {}, "codex_pro": {}}, "resources_home": str(self.home)}
        self.assertEqual(routing.eligible(base, "mid")[0], ["oai_paid", "claude_code", "codex_pro"])  # unchanged without the flag
        names, skipped = routing.eligible({**base, "economic_routing": True}, "mid")
        self.assertEqual(names, ["codex_pro", "claude_code"])
        self.assertTrue(any(n == "oai_paid" and "allow_metered" in r for n, r in skipped))


class Credits(Base):
    def test_credit_consumption_remaining_and_expiry(self):
        self.store.append_new([{"schema": 1, "eid": "g", "kind": "credit", "type": "grant", "ts": R.iso(NOW - dt.timedelta(days=3)), "account": "promo", "usd": 100.0,
                                "expires": R.iso(NOW + dt.timedelta(days=30))}])
        self.store.append_new([R.usage_row(source="t", native="p1", ts=R.iso(NOW - dt.timedelta(days=1)), account="promo", model="m", tokens={"in": 1, "out": 1, "cr": 0, "cw": 0},
                                           mechanism="promo", promo_usd=2.10, q={"promo_usd": "calculated"})])
        c = self.summary()["accounts"]["promo"]["credits"]
        self.assertEqual((c["consumed_usd"], c["left_usd"], c["left_quality"]), (2.10, 97.9, "calculated"))
        self.store.append_new([{"schema": 1, "eid": "b", "kind": "credit", "type": "balance", "ts": R.iso(NOW), "account": "promo", "usd": 90.0}])
        c2 = self.summary()["accounts"]["promo"]["credits"]
        self.assertEqual((c2["left_usd"], c2["left_quality"]), (90.0, "observed"))  # an observed balance outranks arithmetic
        expired = self.summary(now=NOW + dt.timedelta(days=40), window="rolling7")["accounts"]["promo"]["credits"]
        self.assertTrue(expired["expired"])
        self.assertAlmostEqual(expired["expired_unused_usd"], 97.9)


class MixedExecution(Base):
    def test_mixed_subscription_metered_promo_and_free_totals_and_footer(self):
        mk = lambda n, acct, mech, **kw: R.usage_row(source="t", native=n, ts="2026-12-18T10:00:00Z", account=acct, model="m", mechanism=mech, **kw)
        self.store.append_new([
            mk("a", "claude_code", "subscription", tokens={"in": 1000, "out": 1000, "cr": 8000, "cw": 0}, usd_metered=0.0, ref_usd=0.03, q={"ref_usd": "calculated"}),
            mk("b", "oai_paid", "metered", tokens={"in": 100, "out": 50, "cr": 0, "cw": 0}, usd_metered=3.45, ref_usd=3.45, q={"usd_metered": "calculated", "ref_usd": "calculated"}),
            mk("c", "promo", "promo", tokens={"in": 10, "out": 5, "cr": 0, "cw": 0}, promo_usd=2.10, ref_usd=2.10, q={"ref_usd": "calculated"}),
            mk("d", "oai_free", "free", tokens={"in": 70, "out": 5, "cr": 0, "cw": 0}, usd_metered=0.0)])
        s = self.summary()
        txt = R.footer(s, None, "detailed", ["free", "subscription", "metered"])
        self.assertIn("Actual marginal cash:      $3.45", txt)
        self.assertIn("claude_code: $100/month", txt)
        self.assertIn("Routing priority:          free > subscription > metered", txt)
        self.assertEqual(s["accounts"]["oai_paid"]["totals"]["usd_metered"], 3.45)
        self.assertEqual(s["accounts"]["claude_code"]["totals"]["usd_metered"], 0.0)  # subscription tokens carry no marginal cash

    def test_footer_omits_accounts_that_do_not_exist(self):
        (self.home / "resources.json").write_text(json.dumps({"accounts": {"only": {"mechanism": "free"}}}))
        txt = R.footer(R.summarize(self.home, window="rolling7", now=NOW))
        for absent in ("codex", "$100/month", "promo"):
            self.assertNotIn(absent, txt)

    def test_json_report_round_trips_and_explain_lists_exclusions(self):
        self.store.append_new([R.usage_row(source="t", native="z", ts="2026-12-18T10:00:00Z", account="oai_paid", model="m", tokens={"in": 1, "out": 1, "cr": 0, "cw": 0},
                                           mechanism="metered", usd_metered=1.0)])
        j = json.loads(json.dumps(self.summary(), default=str))
        self.assertEqual(j["accounts"]["oai_paid"]["totals"]["usd_metered"], 1.0)
        text = R.explain(self.home, window="rolling7", now=NOW)
        self.assertIn("shadowed by native records", text)
        self.assertIn("malformed lines", text)


class RouterLedgerAndCli(Base):
    def test_router_ledger_settle_replaces_reservation_and_unsettled_is_estimate(self):
        led = self.tmp / "spend.jsonl"
        write_lines(led, [{"kind": "reservation", "id": "r1", "account": "oai_paid", "model": "m", "ts": "2026-12-18T10:00:00Z", "in": 0, "out": 0, "usd": 0.5},
                          {"kind": "settle", "id": "r1", "account": "oai_paid", "model": "m", "ts": "2026-12-18T10:00:05Z", "in": 100, "cached": 20, "out": 10, "usd": 0.2},
                          {"kind": "reservation", "id": "r2", "account": "oai_paid", "model": "m", "ts": "2026-12-18T10:01:00Z", "in": 0, "out": 0, "usd": 0.3}])
        rows, _ = R.ingest_ledger(self.cfg, self.prices, led)
        self.assertEqual(len(rows), 2)
        by = {r["native"].split(":")[2]: r for r in rows}
        self.assertEqual((by["r1"]["usd_metered"], by["r1"]["q"]["usd_metered"], by["r1"]["tokens"]["in"]), (0.2, "calculated", 80))
        self.assertEqual((by["r2"]["usd_metered"], by["r2"]["q"]["usd_metered"]), (0.3, "estimated"))
        self.assertEqual(by["r1"]["ref_usd"], 0.2)  # metered: reference equals the billed amount
        self.store.append_new(rows)
        t = self.summary()["accounts"]["oai_paid"]["totals"]
        self.assertAlmostEqual(t["usd_metered"], 0.5)
        self.assertEqual(t["q"]["usd_metered"], "estimated")  # includes an unsettled reservation

    def test_zero_config_footer_reads_the_router_ledger_and_does_not_call_a_subscription_cli_lane_free(self):
        home = self.tmp / "zc"
        home.mkdir()
        (home / "router.json").write_text(json.dumps({"accounts": {"codex_local": {"kind": "cli", "subscription": True}}}), encoding="utf-8")
        write_lines(home / "spend.jsonl", [{"kind": "settle", "id": "a", "account": "codex_local", "model": "cli:codex", "ts": "2026-12-19T18:18:34+00:00", "in": 100, "cached": 10, "out": 5, "usd": 0.0}])
        import io
        buf = io.StringIO()
        R.print_run_footer(buf, since=dt.datetime(2026, 12, 19, 18, 18, 34, 900000, tzinfo=dt.timezone.utc), home=home)  # started 0.9 s into the second the row is stamped with
        text = buf.getvalue()
        self.assertIn("105", text)  # codex ledger rows: cached is a subset of in
        self.assertNotIn("free tier", text)

    def test_same_named_ledgers_in_different_folders_never_collide(self):
        for d in ("a", "b"):
            write_lines(self.tmp / d / "pilot_spend.jsonl", [{"account": "oai_paid", "model": "m", "ts": "2026-12-18T10:00:00Z", "in": 10, "out": 1, "usd": 0.1}])  # no id: indexed
        rows = R.ingest_ledger(self.cfg, self.prices, self.tmp / "a" / "pilot_spend.jsonl")[0] + R.ingest_ledger(self.cfg, self.prices, self.tmp / "b" / "pilot_spend.jsonl")[0]
        self.assertEqual(self.store.append_new(rows)["added"], 2)
        self.assertEqual(R.expand_paths([str(self.tmp / "*" / "pilot_spend.jsonl")]), sorted(str(self.tmp / d / "pilot_spend.jsonl") for d in ("a", "b")))

    def test_oldest_ledger_rows_without_account_or_usd_are_unattributed_not_guessed(self):
        led = self.tmp / "old.jsonl"
        write_lines(led, [{"date": "2026-11-01", "ts": "2026-11-01T10:00:00Z", "model": "gpt-5.4-mini", "label": "x", "in": 100, "out": 10}])
        rows, _ = R.ingest_ledger(self.cfg, self.prices, led)
        r = rows[0]
        self.assertEqual((r["account"], r["mechanism"], r["usd_metered"], r["via"]), ("unattributed_legacy", "unknown", None, ""))

    def test_codex_cli_lane_books_real_tokens_and_extracts_the_final_message(self):
        script = self.tmp / "fakecodex.py"
        script.write_text("import sys,json\nsys.stdin.read()\n"
                          "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'DONE'}}))\n"
                          "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':1000,'cached_input_tokens':400,'output_tokens':50}}))\n")
        cfg = {"accounts": {"cx": {"kind": "cli", "cmd": [sys.executable, str(script)], "usage_format": "codex", "output_format": "codex_json"}}}
        log = self.tmp / "s.jsonl"
        rc, out = routing.run_cli(cfg, "cx", "task", self._t.name, log, "p/t.md", self.tmp)
        self.assertEqual((rc, out), (0, "DONE"))
        settle = [json.loads(l) for l in log.read_text().splitlines() if '"settle"' in l][0]
        self.assertEqual((settle["in"], settle["cached"], settle["out"], settle["usage"]), (1000, 400, 50, "observed"))

    def test_cli_entry_point_delegates(self):
        from taskrail import cli
        self.assertEqual(cli.main(["resources", "--home", str(self.home), "report", "--format", "json", "--window", "rolling7"]), 0)


class Epochs(Base):
    def test_same_plan_name_before_active_from_is_a_prior_period_not_the_current_subscription(self):
        cfg = {"accounts": self.cfg["accounts"], "codex": {"plan_accounts": {"pro": {"account": "codex_pro", "active_from": "2026-12-14T00:00:00Z", "prior_account": "codex_pro_prior"}}}}
        write_lines(self.tmp / "cx" / "old.jsonl", codex_events("S-old", [100], plan="pro", ts="2026-12-01T10:00:00Z"))
        write_lines(self.tmp / "cx" / "new.jsonl", codex_events("S-new", [100], plan="pro", ts="2026-12-20T10:00:00Z", used=5.0, resets=int(NOW.timestamp()) + 86400))
        rows = R.ingest_codex(cfg, self.prices, self.tmp / "cx")
        accts = {r["native"].split(":")[0]: r["account"] for r in rows if r["kind"] == "usage"}
        self.assertEqual(accts, {"S-old": "codex_pro_prior", "S-new": "codex_pro"})

    def test_rebuild_keeps_manual_observations_and_credits_and_drops_derived_rows(self):
        self.store.append_new([R.usage_row(source="codex_session", native="a", ts="2026-12-18T10:00:00Z", account="x", model="m", tokens={"in": 1, "out": 1, "cr": 0, "cw": 0}, mechanism="free"),
                               dict(allowance("m1", "codex_pro", 10.0, NOW + dt.timedelta(days=1)), source="manual"),
                               {"schema": 1, "eid": "c1", "kind": "credit", "type": "grant", "ts": R.iso(NOW), "account": "promo", "usd": 5.0}])
        info = self.store.archive_derived()
        self.assertEqual(info["kept"], 2)
        self.assertTrue(Path(info["archived"]).exists())  # nothing is destroyed
        events, _ = self.store.load()
        self.assertEqual(sorted(e["kind"] for e in events), ["allowance", "credit"])

    def test_routed_codex_run_is_linked_to_its_native_session_without_double_counting(self):
        write_lines(self.tmp / "cx" / "r.jsonl", codex_events("T-77", [1000]))
        led = self.tmp / "spend.jsonl"
        write_lines(led, [{"kind": "settle", "id": "q1", "account": "codex_plus", "model": "cli:codex", "ts": "2026-12-19T10:00:05Z", "in": 995, "cached": 2, "out": 5, "usd": 0,
                           "family": "codex", "native_session": "T-77", "label": "proj/task.md"}])
        cfg = {"accounts": {**self.cfg["accounts"], "codex_plus": {"mechanism": "subscription"}}, "codex": {"plan_accounts": {"plus": "codex_plus"}}}
        (self.home / "resources.json").write_text(json.dumps(cfg))
        rows = R.ingest_codex(cfg, self.prices, self.tmp / "cx") + R.ingest_ledger(cfg, self.prices, led)[0]
        self.store.append_new(rows)
        s = R.summarize(self.home, window=None, now=NOW)
        self.assertEqual(len(s["audit"]["shadowed"]), 1)
        self.assertEqual(s["accounts"]["codex_plus"]["totals"]["n"], 1)  # once, not twice
        self.assertEqual(s["coverage"].get("routed"), 1000)  # and it is attributed to TaskRail, not 'direct'
        self.assertTrue(codexpro.thread_id(json.dumps({"type": "thread.started", "thread_id": "T-77"})) == "T-77")


class FooterBehaviour(Base):
    def test_compact_hides_idle_lanes_detailed_shows_them_and_auth_and_session_lines_appear(self):
        write_lines(self.tmp / "cx" / "r.jsonl", codex_events("S-p", [100], plan="pro", used=18.4, resets=int(NOW.timestamp()) + 3 * 86400, ts="2026-12-19T17:00:00Z"))
        self.store.append_new(R.ingest_codex(self.cfg, self.prices, self.tmp / "cx"))
        rep = self.summary()
        run = R.summarize(self.home, window=None, since=NOW - dt.timedelta(hours=2), now=NOW)
        compact = R.footer(rep, run, "compact", ["free", "subscription"], {"codex_pro": "verified"})
        self.assertIn("Authentication:          verified", compact)
        self.assertIn("Session tokens:", compact)
        self.assertIn("Weekly tokens:", compact)
        self.assertIn("Current run:", compact)
        self.assertNotIn("oai_free", compact)  # idle lane: hidden in compact
        self.assertIn("oai_free", R.footer(rep, run, "detailed"))

    def test_run_footer_prints_to_the_given_stream_and_never_raises(self):
        import io
        led = self.tmp / "spend.jsonl"
        write_lines(led, [{"kind": "settle", "id": "a", "account": "oai_paid", "model": "m", "ts": R.iso(NOW), "in": 10, "cached": 0, "out": 1, "usd": 0.7}])
        self.cfg["sources"] = {"ledgers": [str(led)]}
        (self.home / "resources.json").write_text(json.dumps(self.cfg))
        buf = io.StringIO()
        R.print_run_footer(buf, since=dt.datetime(2020, 1, 1, tzinfo=UTC), home=self.home)
        self.assertIn("TASKRAIL RESOURCE STATUS", buf.getvalue())
        self.assertIn("Actual marginal cash", buf.getvalue())


class AllocatorEconomics(Base):
    def _alloc(self, now=NOW):
        from taskrail import interrupts as I
        econ = R.Economics(self.home, now=now)
        return I.Allocator(I.BudgetNode("lane", 200000, review_reserve=0.05), econ=econ, lanes={"cheap": ["oai_free", "claude_code"], "mid": ["codex_pro", "oai_paid"]})

    def _act(self, importance):
        from taskrail import interrupts as I
        return I.Action("independent_review", "r", [I.Signal("d", "r", "k", ["REC", "text"], importance, 0.9)])

    def test_lane_choice_follows_economics_and_cash_never_silently_used(self):
        p = self._alloc().plan(self._act(0.9))  # strong tier, no usable observation yet: Codex lane chosen by class, metered refused
        self.assertEqual((p.role, p.lane, p.marginal), ("review", "codex_pro", "subscription"))
        self.store.append_new([allowance("e1", "codex_pro", 99.5, NOW + dt.timedelta(days=2))])  # exhausted: the only other 'mid' lane is metered
        p2 = self._alloc().plan(self._act(0.9))
        self.assertEqual(p2.role, "stop")
        self.assertIn("no usable lane", p2.reason)
        self.assertIn("allow_metered", p2.reason)

    def test_surplus_prepaid_capacity_lowers_the_bar_for_deeper_independent_review(self):
        mid = self._act(0.65)  # below the usual 0.8 bar for the stronger tier
        self.assertEqual(self._alloc().plan(mid).performer, "cheap")
        self.store.append_new([allowance("e2", "codex_pro", 20.0, NOW + dt.timedelta(days=2))])  # 80% left, 2 of 7 days to go: perishable surplus
        p = self._alloc().plan(mid)
        self.assertEqual((p.performer, p.lane), ("mid", "codex_pro"))
        self.assertIn("surplus prepaid capacity", p.reason)

    def test_without_economics_planning_is_unchanged(self):
        from taskrail import interrupts as I
        p = I.Allocator(I.BudgetNode("lane", 200000)).plan(self._act(0.9))
        self.assertEqual((p.performer, p.lane), ("mid", ""))


class ValidationGate(Base):
    def test_gated_lane_is_unusable_until_a_successful_validation_is_recorded(self):
        self.cfg["accounts"]["codex_pro"]["require_validation"] = True
        (self.home / "resources.json").write_text(json.dumps(self.cfg))
        ok, refused = R.Economics(self.home, now=NOW).rank(["codex_pro", "claude_code"])
        self.assertEqual([l["name"] for l in ok], ["claude_code"])
        self.assertIn("awaiting validation", dict(refused)["codex_pro"])
        rec = lambda eid, good: self.store.append_new([{"schema": 1, "eid": eid, "kind": "validation", "ts": R.iso(NOW), "account": "codex_pro", "ok": good}])
        rec("v1", False)
        self.assertIn("failed", dict(R.Economics(self.home, now=NOW).rank(["codex_pro"])[1])["codex_pro"])
        events, _ = self.store.load()
        rec("v2", True)
        ok2, _ = R.Economics(self.home, now=NOW + dt.timedelta(seconds=1)).rank(["codex_pro"])
        self.assertEqual([l["name"] for l in ok2], ["codex_pro"])

    def test_validate_checks_the_plan_after_the_workload_so_a_fresh_upgrade_can_be_confirmed(self):
        order = []
        logged = {"installed": True, "state": "logged_in", "mechanism": "subscription", "detail": "x"}
        def work(**k):
            order.append("workload"); return {"ok": True, "exit": 0, "tokens": None, "limited": False}
        def ver(*a, **k):
            order.append("verify"); return {"verified": True, "status": "verified", "login": logged}
        with mock.patch.object(codexpro, "login_status", return_value=logged), mock.patch.object(codexpro, "validate_workload", side_effect=work), mock.patch.object(codexpro, "verify", side_effect=ver):
            rc = codexpro.main(["validate", "--record", "--home", str(self.home)])
        self.assertEqual((rc, order), (0, ["workload", "verify"]))
        self.assertTrue([e for e in R.Store(self.home).load()[0] if e["kind"] == "validation" and e["ok"]])

    def test_validate_refuses_to_run_on_a_metered_login(self):
        with mock.patch.object(codexpro, "login_status", return_value={"installed": True, "state": "logged_in", "mechanism": "metered", "detail": "x"}), \
                mock.patch.object(codexpro, "telemetry", return_value=None), mock.patch.object(codexpro, "validate_workload") as vw:
            rc = codexpro.main(["validate", "--record", "--home", str(self.home)])
        self.assertEqual(rc, 1)
        vw.assert_not_called()  # an API-key login must never be exercised as a subscription lane


class CodexProvider(unittest.TestCase):
    def test_login_classification_separates_subscription_from_api_key(self):
        self.assertEqual(codexpro.classify_login("Logged in using ChatGPT"), ("logged_in", "subscription"))
        self.assertEqual(codexpro.classify_login("Logged in using an API key - sk-***"), ("logged_in", "metered"))
        self.assertEqual(codexpro.classify_login("Not logged in"), ("logged_out", None))

    def test_verify_states(self):
        def fake(mech, state="logged_in"):
            return {"installed": True, "state": state, "mechanism": mech, "detail": "x"}
        tel = {"plan": "pro", "observed_at": NOW}

        def check(login, telemetry):
            with mock.patch.object(codexpro, "login_status", return_value=login), mock.patch.object(codexpro, "telemetry", return_value=telemetry):
                return codexpro.verify("pro")

        self.assertTrue(check(fake("subscription"), tel)["verified"])
        self.assertIn("plan_mismatch", check(fake("subscription"), dict(tel, plan="plus"))["status"])
        self.assertIn("refused", check(fake("metered"), tel)["status"])
        self.assertIn("unconfirmed", check(fake("subscription"), None)["status"])
        self.assertIn("unavailable", check(fake(None, "logged_out"), None)["status"])

    def test_subscription_process_environment_never_carries_api_keys(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x", "CODEX_API_KEY": "y", "KEEP": "1"}):
            env = codexpro._env("~/somewhere")
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("CODEX_API_KEY", env)
        self.assertEqual(env["KEEP"], "1")
        self.assertIn("CODEX_HOME", env)

    def test_templates_isolate_the_account_and_drop_keys(self):
        a = codexpro.router_account("codex_pro")
        self.assertEqual((a["kind"], a["home_env"]), ("cli", "CODEX_HOME"))
        self.assertIn("OPENAI_API_KEY", a["env_drop"])
        self.assertEqual(a["cmd"][-1], "-")  # task text via stdin, no shell
        self.assertEqual(codexpro.resources_account()["mechanism"], "subscription")

    def test_telemetry_reads_plan_without_opening_auth_files(self):
        with tempfile.TemporaryDirectory() as d:
            write_lines(Path(d) / "sessions" / "r.jsonl", codex_events("S", [10], plan="pro"))
            (Path(d) / "auth.json").write_text("SECRET-DO-NOT-READ")
            opened, real_open = [], open

            def spy(f, *a, **k):
                opened.append(str(f))
                return real_open(f, *a, **k)

            with mock.patch("builtins.open", spy):
                t = codexpro.telemetry(codex_home=d)
            self.assertEqual(t["plan"], "pro")
            self.assertFalse(any("auth.json" in p for p in opened))

    def test_validation_workload_parses_reply_and_tokens(self):
        out = "\n".join([json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "OK"}}),
                         json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 2}})])
        with mock.patch.object(codexpro.subprocess, "run", return_value=mock.Mock(returncode=0, stdout=out, stderr="")):
            r = codexpro.validate_workload(exe="codex")
        self.assertTrue(r["ok"])
        self.assertEqual(r["tokens"], {"input": 50, "cached": 10, "output": 2})


if __name__ == "__main__":
    unittest.main()
