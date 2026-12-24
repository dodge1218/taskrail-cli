"""Known usage records with known totals: every token is counted once, whatever each provider calls it, and dollars follow the ledger."""
import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from taskrail import audit, impact, resources as R, usage_wrap
from taskrail.router import Agent

# Aggregate of 270 recorded runs (router convention: `in` includes cache reads and cache writes).
FRESH, READ, WRITE, OUT = 8_500, 48_883_632, 8_479_455, 1_150_162
TOTAL = 58_521_749
MODEL = "claude-haiku-5-5"  # in 0.10, read 0.01, write 0.125, out 0.50 per million


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        p = mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(self.d / "home")})
        p.start()
        self.addCleanup(p.stop)
        (self.d / "home").mkdir()

    def ledger(self, rows, mechanism="metered"):
        p = self.d / "spend.jsonl"
        p.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        cfg = {"accounts": {"a": {"mechanism": mechanism}}}
        return cfg, p

    def settle(self, rid="r1", **kw):
        usd = round((FRESH * 0.10 + READ * 0.01 + WRITE * 0.125 + OUT * 0.50) / 1e6, 6)
        return {"kind": "settle", "id": rid, "ts": "2026-12-20T00:00:00+00:00", "date": "2026-12-20", "account": "a", "model": MODEL,
                "in": FRESH + READ + WRITE, "cached": READ, "cache_write": WRITE, "out": OUT, "usd": usd, **kw}


class RouterLedger(Base):
    def test_recorded_aggregate_counts_cache_writes_once(self):
        cfg, p = self.ledger([self.settle()])
        rows, _ = R.ingest_ledger(cfg, R.load_prices(cfg, self.d), p)
        self.assertEqual(rows[0]["tokens"], {"in": FRESH, "out": OUT, "cr": READ, "cw": WRITE})
        self.assertEqual(R.total(rows)["processed"], TOTAL)  # 67,001,204 when writes were counted twice

    def test_dollars_are_the_ledger_amount_and_agree_with_the_category_prices(self):
        cfg, p = self.ledger([self.settle()])
        paid = R.ingest_ledger(cfg, R.load_prices(cfg, self.d), p)[0][0]
        self.assertAlmostEqual(paid["usd_metered"], 2.124699, places=6)
        cfg, p = self.ledger([self.settle(usd=0)], "free")  # a free lane has no invoice: its reference value comes from the token split
        self.assertAlmostEqual(R.ingest_ledger(cfg, R.load_prices(cfg, self.d), p)[0][0]["ref_usd"], 2.124699, places=6)

    def test_reservation_retry_and_reimport_do_not_add(self):
        rows = [{**self.settle(), "kind": "reservation", "cached": 0, "cache_write": 0}, self.settle(),
                {**self.settle("r2"), "in": 0, "cached": 0, "cache_write": 0, "out": 0, "usd": 0.0, "error": "HTTP 529"}, self.settle("r3")]
        cfg, p = self.ledger(rows)
        got = R.ingest_ledger(cfg, R.load_prices(cfg, self.d), p)[0]
        self.assertEqual(R.total(got)["processed"], 2 * TOTAL)  # r1 and r3; the failed attempt adds nothing
        store = R.Store(self.d / "home")
        self.assertEqual(store.append_new(got)["added"], 3)
        self.assertEqual(store.append_new(got), {"added": 0, "duplicate": 3, "invalid": 0})

    def test_no_cache_rows_are_unchanged(self):
        cfg, p = self.ledger([{**self.settle(), "in": 100, "cached": 0, "cache_write": 0, "out": 7}])
        self.assertEqual(R.ingest_ledger(cfg, R.load_prices(cfg, self.d), p)[0][0]["tokens"], {"in": 100, "out": 7, "cr": 0, "cw": 0})

    def test_impact_usage_shows_only_fresh_input_as_fresh(self):
        _, p = self.ledger([self.settle()])
        with mock.patch.object(impact, "record", side_effect=lambda u: self.got.append(u) or True):
            self.got = []
            impact.ingest_ledger(p)
        self.assertEqual([self.got[0][k] for k in ("fresh", "cache_read", "cache_write", "output")], [FRESH, READ, WRITE, OUT])


class NativeRecords(Base):
    def test_codex_reads_and_writes_are_parts_of_input(self):
        use = {"input_tokens": 100, "cached_input_tokens": 40, "cache_write_input_tokens": 50, "output_tokens": 10, "total_tokens": 110}
        ev = {"type": "event_msg", "timestamp": "2026-12-19T10:00:00Z", "payload": {"type": "token_count", "info": {"total_token_usage": use, "last_token_usage": use}}}
        (self.d / "s").mkdir()
        (self.d / "s" / "a.jsonl").write_text((json.dumps(ev) + "\n") * 2, encoding="utf-8")  # the CLI repeats events
        rows = [r for r in R.ingest_codex({"accounts": {}}, {}, self.d / "s") if r["kind"] == "usage"]
        self.assertEqual([r["tokens"] for r in rows], [{"in": 10, "out": 10, "cr": 40, "cw": 50}])
        self.assertEqual(R.total(rows)["processed"], 110)

    def test_claude_categories_are_separate_and_one_hour_writes_keep_their_price(self):
        u = {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 300, "output_tokens": 20,
             "cache_creation": {"ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 200}}
        m = {"type": "assistant", "timestamp": "2026-12-19T10:00:00Z", "message": {"id": "m1", "model": "claude-opus-5-5", "usage": u}}
        (self.d / "p" / "x").mkdir(parents=True)
        (self.d / "p" / "x" / "s.jsonl").write_text((json.dumps(m) + "\n") * 3, encoding="utf-8")
        cfg = {"accounts": {}}
        rows = R.ingest_claude(cfg, R.load_prices(cfg, self.d), self.d / "p")
        self.assertEqual(len(rows), 1)
        self.assertEqual(R.total(rows)["processed"], 1330)
        self.assertEqual(rows[0]["extra"], {"cache_write_1h": 200})
        want = (10 * 4 + 1000 * 0.20 + 100 * 5 + 200 * 8 + 20 * 20) / 1e6
        self.assertAlmostEqual(rows[0]["ref_usd"], want, places=12)
        p = audit.DEFAULT_PRICES["claude-opus-5-5"]
        self.assertAlmostEqual(audit.call_usd(p, dict(fresh=10, read=1000, write=300, w1=200, out=20)), want, places=12)


class Receipts(Base):
    def wrap(self, source, *events):
        t = usage_wrap.UsageTracker(source)
        for i, e in enumerate(events):
            t.ingest(json.dumps(e), i)
        return t.payload()

    def ingest(self, payload):
        (self.d / "r").mkdir(exist_ok=True)
        (self.d / "r" / "u.json").write_text(json.dumps(payload), encoding="utf-8")
        return R.ingest_receipts({"accounts": {}}, {}, self.d / "r")[0]["tokens"]

    def test_claude_and_codex_wrappers_agree_and_survive_ingestion(self):
        claude = self.wrap("claude", {"type": "result", "usage": {"input_tokens": 10, "cache_read_input_tokens": 40, "cache_creation_input_tokens": 50,
                                                                  "output_tokens": 10, "cache_creation": {"ephemeral_1h_input_tokens": 30}}})
        codex = self.wrap("codex", {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "cache_write_input_tokens": 50, "output_tokens": 10}})
        self.assertEqual(claude, {"tokens": 110, "input": 100, "cached": 40, "output": 10, "source": "claude", "cache_write": 50, "cache_write_1h": 30})
        self.assertEqual(codex, {"tokens": 110, "input": 100, "cached": 40, "output": 10, "source": "codex", "cache_write": 50})
        for p in (claude, codex):
            self.assertEqual(self.ingest(p), {"in": 10, "out": 10, "cr": 40, "cw": 50})

    def test_receipts_from_older_versions_keep_their_meaning(self):
        self.assertEqual(self.ingest({"tokens": 110, "input": 60, "cached": 40, "output": 10, "source": "claude"}), {"in": 60, "out": 10, "cr": 40, "cw": 0})
        self.assertEqual(self.ingest({"tokens": 150, "input": 100, "cached": 40, "output": 10, "source": "codex"}), {"in": 60, "out": 10, "cr": 40, "cw": 0})


class RouterCalls(Base):
    def agent(self, provider="openai", max_tokens=None, credit=5.0, **price):
        (self.d / "t.md").write_text("task", encoding="utf-8")
        key = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
        (self.d / "a.env").write_text(f"{key}=synthetic\n", encoding="utf-8")
        cfg = {"tiers": {"cheap": "m"}, "spend_log": "spend.jsonl", "max_output_tokens_per_call": 1000,
               "accounts": {"a": {"provider": provider, "env_file": "a.env", "limit": "usd", "credit_usd": credit, "tiers": {"cheap": "m"}}},
               "usd_per_1m": {"m": {"in": 2.0, "cached": 0.2, "out": 10.0, **price}}}
        (self.d / "router.json").write_text(json.dumps(cfg), encoding="utf-8")
        return Agent(argparse.Namespace(root=str(self.d), config=str(self.d / "router.json"), task="t.md", tier="cheap", account="a", effort="low",
                                        allow=None, log=None, web=False, max_searches=0, max_tokens=max_tokens))

    def reply(self, body):
        class Fake:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s, *a): return json.dumps(body).encode()
        return mock.patch("urllib.request.urlopen", return_value=Fake())

    BODY = {"id": "x", "output": [], "usage": {"input_tokens": 100, "input_tokens_details": {"cached_tokens": 40, "cache_write_tokens": 50}, "output_tokens": 10}}

    def test_openai_cache_writes_are_priced_and_counted_once(self):
        ag = self.agent()
        with self.reply(self.BODY):
            ag.call([{"role": "user", "content": "x"}], est_chars=300)
        s = [json.loads(x) for x in (self.d / "spend.jsonl").read_text().splitlines()][-1]
        self.assertEqual((s["in"], s["cached"], s["cache_write"], s["out"]), (100, 40, 50, 10))
        self.assertAlmostEqual(s["usd"], (10 * 2 + 40 * 0.2 + 50 * 2.5 + 10 * 10) / 1e6, places=6)
        self.assertEqual(ag.used["tokens"], 110)
        self.assertEqual(R.total(R.ingest_ledger({"accounts": {}}, {}, self.d / "spend.jsonl")[0])["processed"], 110)

    def test_task_token_cap_uses_the_true_total(self):
        ag = self.agent(max_tokens=2220)  # one call used 110; the next needs 100 + 1000. Counting reads or writes twice would refuse it
        with self.reply(self.BODY):
            ag.call([{"role": "user", "content": "x"}], est_chars=300)
            ag.task_cap = 110 + 1100
            ag.call([{"role": "user", "content": "x"}], est_chars=300)
            ag.task_cap = 220 + 1099
            with self.assertRaises(OverflowError):
                ag.call([{"role": "user", "content": "x"}], est_chars=300)

    def test_reservation_covers_a_prompt_that_is_written_to_the_cache(self):
        ag = self.agent("anthropic")
        worst = ag.worst_usd(1000, 1000)
        self.assertAlmostEqual(worst, (1000 * 2.5 + 1000 * 10) / 1e6)
        self.assertGreaterEqual(worst, ag.usd(1000, 0, 1000, write=1000))
        self.assertAlmostEqual(self.agent("openai").worst_usd(1000, 1000), (1000 * 2.5 + 1000 * 10) / 1e6)  # no write price configured: settled at 1.25x, so reserved at 1.25x


if __name__ == "__main__":
    unittest.main()
