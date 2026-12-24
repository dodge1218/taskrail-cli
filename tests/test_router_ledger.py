from __future__ import annotations

import argparse
import datetime
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from taskrail.router import Agent


REPO_ROOT = Path(__file__).resolve().parents[1]


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


class OaiLedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.budget_dir = self.root / "budget"
        self.budget_dir.mkdir()
        (self.root / ".secrets").mkdir()
        (self.root / "t.md").write_text("task", encoding="utf-8")
        today = datetime.datetime.now(datetime.timezone.utc).date()  # the router dates everything in UTC
        models = {
            "tiers": {"cheap": "gpt-test"},
            "accounts": {
                "free": {
                    "env_file": "budget/openai.env",
                    "limit": "daily_token_cap",
                },
                "paid": {
                    "env_file": "budget/openai.env",
                    "limit": "usd",
                    "credit_usd": 3.7,
                    "reserve_usd": 0.0,
                    "expires": today.isoformat(),
                    "pace_multiplier": 1.0,
                },
            },
            "usd_per_1m": {
                "gpt-test": {
                    "in": 1000,
                    "cached": 100,
                    "out": 1000,
                }
            },
            "daily_token_cap": {"gpt-test": 2500},
        }
        models["spend_log"] = "budget/spend.jsonl"
        models["max_output_tokens_per_call"] = 1000
        (self.root / "router.json").write_text(json.dumps(models), encoding="utf-8")
        (self.budget_dir / "openai.env").write_text("OPENAI_API_KEY=test\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_agent(self, account: str = "paid") -> Agent:
        args = argparse.Namespace(
            root=str(self.root),
            config=str(self.root / "router.json"),
            task="t.md",
            tier="cheap",
            account=account,
            effort="low",
            allow=None,
            log=None,
            web=False,
            max_searches=0,
            max_tokens=None,
        )
        return Agent(args)

    def ledger_rows(self) -> list[dict]:
        log = self.root / "budget" / "spend.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_successful_call_writes_reservation_then_settle_and_check_uses_settle(self) -> None:
        agent = self.make_agent("paid")
        payload = {
            "id": "resp_1",
            "usage": {
                "input_tokens": 100,
                "output_tokens": 50,
                "input_tokens_details": {"cached_tokens": 10},
            },
            "output": [],
        }
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(json.dumps(payload).encode("utf-8"))):
            result = agent.call([{"role": "user", "content": "hi"}], est_chars=6000)
        self.assertEqual(result["id"], "resp_1")
        rows = self.ledger_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["kind"], "reservation")
        self.assertEqual(rows[1]["kind"], "settle")
        self.assertEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual(rows[0]["in"], 2000)
        self.assertEqual(rows[0]["out"], 1000)
        self.assertEqual(rows[0]["usd"], 3.5)  # the whole prompt could be written to a cache at 1.25x
        self.assertEqual(rows[1]["in"], 100)
        self.assertEqual(rows[1]["cached"], 10)
        self.assertEqual(rows[1]["out"], 50)
        self.assertEqual(rows[1]["usd"], 0.141)
        self.assertEqual(agent.rows(), [rows[1]])
        agent.check(3000)

    def test_http_error_settles_reservation_to_zero_and_reraises(self) -> None:
        agent = self.make_agent("paid")
        err = urllib.error.HTTPError("https://api.openai.com/v1/responses", 429, "rate limited", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(urllib.error.HTTPError):
                agent.call([{"role": "user", "content": "hi"}], est_chars=6000)
        rows = self.ledger_rows()
        self.assertEqual([r["kind"] for r in rows], ["reservation", "settle"])
        self.assertEqual(rows[0]["id"], rows[1]["id"])
        self.assertEqual((rows[1]["in"], rows[1]["out"], rows[1]["usd"]), (0, 0, 0.0))
        self.assertEqual(rows[1]["error"], "HTTP 429")
        self.assertEqual(agent.rows(), [rows[1]])

    def test_network_failure_keeps_reservation_counted(self) -> None:
        # a timeout or dropped connection may still have been billed: keep the worst case
        agent = self.make_agent("paid")
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("read timed out")):
            with self.assertRaises(TimeoutError):
                agent.call([{"role": "user", "content": "hi"}], est_chars=6000)
        rows = self.ledger_rows()
        self.assertEqual([r["kind"] for r in rows], ["reservation"])
        self.assertEqual(agent.rows(), rows)

    def test_unsettled_reservation_reduces_available_budget(self) -> None:
        agent = self.make_agent("paid")
        now = datetime.datetime.now(datetime.timezone.utc)
        agent.append_ledger_row({
            "date": now.date().isoformat(),
            "ts": now.isoformat(timespec="seconds"),
            "account": "paid",
            "model": "gpt-test",
            "label": "t.md",
            "kind": "reservation",
            "id": "r1",
            "in": 2000,
            "cached": 0,
            "out": 1000,
            "web_searches": 0,
            "usd": 3.0,
        })
        self.assertEqual(len(agent.rows()), 1)
        with self.assertRaises(OverflowError):
            agent.check(3000)

    def test_old_rows_without_kind_still_count(self) -> None:
        agent = self.make_agent("paid")
        now = datetime.datetime.now(datetime.timezone.utc)
        agent.append_ledger_row({
            "date": now.date().isoformat(),
            "ts": now.isoformat(timespec="seconds"),
            "account": "paid",
            "model": "gpt-test",
            "label": "t.md",
            "in": 2000,
            "cached": 0,
            "out": 1000,
            "web_searches": 0,
            "usd": 3.1,
        })
        self.assertEqual(len(agent.rows()), 1)
        with self.assertRaises(OverflowError):
            agent.check(3000)

    def test_rows_without_account_still_count_for_free(self) -> None:
        agent = self.make_agent("free")
        now = datetime.datetime.now(datetime.timezone.utc)
        agent.append_ledger_row({
            "date": now.date().isoformat(),
            "ts": now.isoformat(timespec="seconds"),
            "model": "gpt-test",
            "label": "t.md",
            "in": 1800,
            "cached": 0,
            "out": 0,
            "usd": 0.0,
        })
        with self.assertRaises(OverflowError):
            agent.check(800)

    def test_telemetry_ignores_settled_reservations(self) -> None:
        now = datetime.datetime.now(datetime.timezone.utc).replace(second=0, microsecond=0)
        ledger = self.root / "budget" / "spend.jsonl"
        rows = [
            {
                "date": now.date().isoformat(),
                "ts": now.isoformat(),
                "account": "paid",
                "model": "gpt-test",
                "label": "t.md",
                "kind": "reservation",
                "id": "a",
                "in": 2000,
                "cached": 0,
                "out": 1000,
                "web_searches": 0,
                "usd": 3.0,
            },
            {
                "date": now.date().isoformat(),
                "ts": now.isoformat(),
                "account": "paid",
                "model": "gpt-test",
                "label": "t.md",
                "kind": "settle",
                "id": "a",
                "in": 100,
                "cached": 10,
                "out": 50,
                "web_searches": 0,
                "usd": 0.141,
            },
            {
                "date": now.date().isoformat(),
                "ts": now.isoformat(),
                "account": "paid",
                "model": "gpt-test",
                "label": "t.md",
                "kind": "reservation",
                "id": "b",
                "in": 2000,
                "cached": 0,
                "out": 1000,
                "web_searches": 0,
                "usd": 3.0,
            },
            {
                "date": now.date().isoformat(),
                "ts": now.isoformat(),
                "account": "paid",
                "model": "gpt-test",
                "label": "t.md",
                "in": 5,
                "cached": 0,
                "out": 5,
                "web_searches": 0,
                "usd": 0.01,
            },
        ]
        ledger.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        out = self.root / "telemetry.json"
        home = self.root / "home"
        home.mkdir()
        start = now.replace(hour=0, minute=0).strftime("%Y-%m-%dT%H:%M")
        end = (now.replace(hour=0, minute=0) + datetime.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "evals" / "log_meter" / "telemetry.py"),
                str(out),
                "--start",
                start,
                "--end",
                end,
                "--home",
                str(home),
                "--ledger",
                str(ledger),
            ],
            text=True,
            capture_output=True,
            check=False,
            cwd=REPO_ROOT,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(report["openai"]["paid|gpt-test"]["calls"], 3)
        self.assertEqual(report["openai"]["paid|gpt-test"]["inp"], 2105)
        self.assertEqual(report["openai"]["paid|gpt-test"]["out"], 1055)
        self.assertEqual(report["openai"]["paid|gpt-test"]["usd"], 3.151)


if __name__ == "__main__":
    unittest.main()


class AnthropicAdapterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "t.md").write_text("task", encoding="utf-8")
        cfg = {
            "tiers": {"cheap": "gpt-x"},
            "accounts": {"ant": {"provider": "anthropic", "env_file": "ant.env", "limit": "usd",
                                 "credit_usd": 3.7, "tiers": {"cheap": "claude-test"}}},
            "usd_per_1m": {"gpt-x": {"in": 1, "cached": 0.1, "out": 1},
                           "claude-test": {"in": 2.0, "cached": 0.1, "out": 10.0}},
            "spend_log": "spend.jsonl", "max_output_tokens_per_call": 1000,
        }
        (self.root / "router.json").write_text(json.dumps(cfg), encoding="utf-8")
        (self.root / "ant.env").write_text('export ANTHROPIC_API_KEY="sk-test"\nOTHER=1\n', encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def agent(self) -> Agent:
        return Agent(argparse.Namespace(root=str(self.root), config=str(self.root / "router.json"), task="t.md",
                                        tier="cheap", account="ant", effort="low", allow=None, log=None,
                                        web=False, max_searches=0, max_tokens=None))

    def test_uses_account_tier_key_and_prices_cache_read_and_write(self) -> None:
        ag = self.agent()
        self.assertEqual((ag.provider, ag.model, ag.key), ("anthropic", "claude-test", "sk-test"))
        payload = {"content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn",
                   "usage": {"input_tokens": 100, "cache_read_input_tokens": 1000,
                             "cache_creation_input_tokens": 400, "output_tokens": 50}}
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse(json.dumps(payload).encode())) as uo:
            ag.call([{"role": "user", "content": "x"}], est_chars=300)
        req = uo.call_args[0][0]
        self.assertTrue(req.full_url.endswith("/v1/messages"))
        self.assertEqual(req.get_header("X-api-key"), "sk-test")
        body = json.loads(req.data)
        self.assertEqual(body["model"], "claude-test")
        self.assertEqual(body["cache_control"], {"type": "ephemeral"})
        self.assertEqual([t["name"] for t in body["tools"]], ["list_dir", "read_file", "write_file", "run"])
        settle = [json.loads(x) for x in (self.root / "spend.jsonl").read_text().splitlines()][-1]
        self.assertEqual((settle["in"], settle["cached"], settle["cache_write"], settle["out"]), (1500, 1000, 400, 50))
        # 100 uncached *2 + 1000 read *0.1 + 400 write *2.5 + 50 out *10, per million
        self.assertAlmostEqual(settle["usd"], (200 + 100 + 1000 + 500) / 1e6, places=6)

    def test_unpriced_model_is_refused(self) -> None:
        cfg = json.loads((self.root / "router.json").read_text())
        del cfg["usd_per_1m"]["claude-test"]
        (self.root / "router.json").write_text(json.dumps(cfg))
        with self.assertRaises(SystemExit):
            self.agent()

    def test_tool_loop_returns_tool_results_in_one_user_message(self) -> None:
        from taskrail import router
        ag = self.agent()
        first = {"content": [{"type": "thinking", "thinking": "", "signature": "s"},
                             {"type": "tool_use", "id": "t1", "name": "list_dir", "input": {"path": "."}},
                             {"type": "tool_use", "id": "t2", "name": "list_dir", "input": {"path": "."}}],
                 "stop_reason": "tool_use", "usage": {"input_tokens": 10, "output_tokens": 5}}
        last = {"content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 20, "output_tokens": 5}}
        seen = []

        def fake(req, timeout=0):
            seen.append(json.loads(req.data))
            return FakeResponse(json.dumps(first if len(seen) == 1 else last).encode())
        with mock.patch("urllib.request.urlopen", side_effect=fake), mock.patch("builtins.print"):
            rc = router.run_anthropic(ag, argparse.Namespace(max_turns=5), "task")
        self.assertEqual(rc, 0)
        msgs = seen[1]["messages"]
        self.assertEqual(msgs[1]["content"][0]["type"], "thinking")  # assistant content passed back unchanged
        self.assertEqual([b["tool_use_id"] for b in msgs[2]["content"]], ["t1", "t2"])
