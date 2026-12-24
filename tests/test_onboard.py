from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from taskrail import onboard


def cfg_with(acct, name="lane"):
    return {"spend_log": "s.jsonl", "accounts": {name: acct}}


class LaneStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_codex_chatgpt_login_is_ok_api_key_login_warns_and_logged_out_says_how(self):
        a = {"kind": "cli", "cap": 5, "limit": "requests_per_day"}
        fake = self.home / "codex.cmd"; fake.write_text("@echo off\n", encoding="utf-8"); fake.chmod(0o755)
        a["cmd"] = [str(fake)]
        for text, state in (("Logged in using ChatGPT", "ok"), ("Logged in using an API key", "warn"), ("Not logged in", "no")):
            st = onboard.lane_status(cfg_with(a), "lane", self.home, run=lambda cmd, env=None, timeout=45, t=text: (0, t))
            self.assertEqual(st["state"], state, text)
        self.assertIn("--login lane", st["next"])

    def test_agy_account_and_meter_are_parsed(self):
        fake = self.home / "agy.cmd"; fake.write_text("@echo off\n", encoding="utf-8"); fake.chmod(0o755)
        a = {"kind": "cli", "cmd": [str(fake)], "cap": 100, "limit": "requests_per_day"}

        def run(cmd, env=None, timeout=45):
            return (0, "Signed in as who@example.com (Google OAuth).") if "--status" in cmd else \
                   (0, "Gemini Models\tWeekly Limit Remaining\t81%\t2026-12-19\nGemini Models\tFive Hour Limit Remaining\t100%\t2026-12-18\n")
        st = onboard.lane_status(cfg_with(a), "lane", self.home, run=run)
        self.assertEqual((st["state"], st["account"]), ("ok", "who@example.com"))
        self.assertIn("Weekly 81% left", st["limit"])

    def test_paid_lane_probe_failure_is_reported_as_expired_not_ok(self):
        fake = self.home / "gemini.cmd"; fake.write_text("@echo off\nset GOOGLE_GENAI_USE_VERTEXAI=true\n", encoding="utf-8"); fake.chmod(0o755)
        a = {"kind": "cli", "paid": True, "allow_paid_wrapper": True, "cmd": [str(fake)], "credit_usd": 5.0, "usd_per_request": 0.05,
             "auth_probe": {"cmd": ["probe"], "env_from_wrapper": True}}
        bad = onboard.lane_status(cfg_with(a), "lane", self.home, run=lambda cmd, env=None, timeout=45: (1, "invalid_grant"))
        self.assertEqual(bad["state"], "warn"); self.assertIn("EXPIRED", bad["account"])
        good = onboard.lane_status(cfg_with(a), "lane", self.home, run=lambda cmd, env=None, timeout=45: (0, "SECRET-TOKEN"))
        self.assertEqual(good["state"], "ok")
        self.assertNotIn("SECRET-TOKEN", json.dumps(good))  # the probe's output is never kept

    def test_api_lane_needs_a_key_and_never_prints_it(self):
        envf = self.home / "k.env"; envf.write_text("export OPENAI_API_KEY=sk-secret\n", encoding="utf-8")
        st = onboard.lane_status({**cfg_with({"env_file": str(envf), "limit": "daily_token_cap"}), "tiers": {"cheap": "m"}, "daily_token_cap": {"m": 10**6},
                                  "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}}}, "lane", self.home)
        self.assertEqual(st["state"], "ok"); self.assertNotIn("sk-secret", json.dumps(st))
        envf.write_text("OTHER=1\n", encoding="utf-8")
        self.assertEqual(onboard.lane_status(cfg_with({"env_file": str(envf)}), "lane", self.home)["state"], "no")


if __name__ == "__main__":
    unittest.main()
