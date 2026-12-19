from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from taskrail import routing

REPO_ROOT = Path(__file__).resolve().parents[1]

# a fake vendor CLI: echoes stdin, the login dir it was given, and whether an API key leaked in
FAKE_CLI = (
    "import os, sys\n"
    "t = sys.stdin.read()\n"
    "leaks = [k for k in ('OPENAI_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_GENAI_USE_VERTEXAI', 'GOOGLE_APPLICATION_CREDENTIALS',"
    " 'GOOGLE_CLOUD_PROJECT', 'MY_SERVICE_TOKEN') if os.environ.get(k)]\n"
    "print('got:' + t.strip(), 'home=' + os.environ.get('FAKE_HOME', '-'), 'key=' + ('LEAK:' + ','.join(leaks) if leaks else 'none'),"
    " 'gca=' + os.environ.get('GOOGLE_GENAI_USE_GCA', '-'))\n"
)


class RoutingPolicyTest(unittest.TestCase):
    cfg = {
        "allow_shared_data": True,
        "policy": {"cheap": ["free", "gem", "ghost"], "heavy": ["opus", "free"]},
        "accounts": {
            "free": {"shared_data": True},
            "gem": {},
            "opus": {"reserve": True},
        },
    }

    def test_reserved_account_only_reachable_from_its_tier(self):
        names, skipped = routing.eligible({**self.cfg, "policy": {"cheap": ["opus"], "heavy": ["opus"]}}, "cheap")
        self.assertEqual(names, [])
        self.assertIn("reserved", skipped[0][1])
        names, _ = routing.eligible({**self.cfg, "policy": {"cheap": ["opus"], "heavy": ["opus"]}}, "heavy")
        self.assertEqual(names, ["opus"])

    def test_shared_data_account_needs_opt_in_and_respects_private(self):
        names, _ = routing.eligible(self.cfg, "cheap")
        self.assertEqual(names, ["free", "gem"])  # "ghost" is undefined and skipped
        names, skipped = routing.eligible(self.cfg, "cheap", private=True)
        self.assertEqual(names, ["gem"])
        self.assertIn("shared-data", dict(skipped)["free"])
        names, _ = routing.eligible({**self.cfg, "allow_shared_data": False}, "cheap")
        self.assertEqual(names, ["gem"])


class DisabledLaneTest(unittest.TestCase):
    def test_disabled_account_is_skipped_by_policy(self):
        cfg = {"policy": {"cheap": ["a", "b"]}, "accounts": {"a": {"disabled": True}, "b": {}}}
        ok, skipped = routing.eligible(cfg, "cheap")
        self.assertEqual(ok, ["b"]); self.assertEqual(skipped, [("a", "disabled")])


class CliWorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "fake.py").write_text(FAKE_CLI, encoding="utf-8")
        (self.root / "t.md").write_text("do the thing", encoding="utf-8")
        self.log = self.root / "spend.jsonl"
        self.cli = {"kind": "cli", "cmd": [sys.executable, str(self.root / "fake.py")],
                    "home": "homes/a", "home_env": "FAKE_HOME", "limit": "requests_per_day", "cap": 2}
        self.cfg = {"spend_log": "spend.jsonl", "accounts": {"gem_a": dict(self.cli)}}
        for k in ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_APPLICATION_CREDENTIALS",
                  "GOOGLE_CLOUD_PROJECT", "MY_SERVICE_TOKEN"):
            os.environ[k] = "should-not-reach-the-cli"
            self.addCleanup(os.environ.pop, k, None)
        self.cli["env_set"] = {"GOOGLE_GENAI_USE_GCA": "true"}
        self.cfg["accounts"]["gem_a"] = dict(self.cli)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, name="gem_a"):
        return routing.run_cli(self.cfg, name, "do the thing", self.root, self.log, "proj/t.md", self.root)

    def test_runs_with_stdin_login_dir_and_scrubbed_keys(self):
        rc, out = self.run_cli()
        self.assertEqual(rc, 0)
        self.assertIn("got:do the thing", out)
        self.assertIn("key=none", out)  # keys, Vertex switches and tokens stripped: the CLI can only use its login
        self.assertIn("gca=true", out)  # env_set applied after the scrub
        self.assertIn(str(self.root / "homes" / "a"), out)
        rows = [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["kind"] for r in rows], ["reservation", "settle"])
        self.assertEqual(rows[1]["usd"], 0.0)
        self.assertEqual(rows[1]["account"], "gem_a")

    def test_daily_request_cap_blocks_before_running(self):
        self.run_cli(); self.run_cli()
        with self.assertRaises(OverflowError) as cm:
            self.run_cli()
        self.assertIn("2/2", str(cm.exception))

    def test_wrapper_script_that_sets_vertex_or_keys_is_refused_not_launched(self):
        shim = self.root / "gemini.cmd"
        shim.write_text("@echo off\nset GOOGLE_GENAI_USE_VERTEXAI=true\nset GEMINI_API_KEY=\nnpx gemini %*\n", encoding="utf-8")
        shim.chmod(0o755)  # so POSIX finds it too; the guard keys on the .cmd suffix
        self.cfg["accounts"]["gem_a"]["cmd"] = [str(shim)]
        with self.assertRaises(OverflowError) as cm:
            self.run_cli()
        self.assertIn("sets paid credentials", str(cm.exception))
        shim.write_text("@echo off\nset GEMINI_API_KEY=\nset GOOGLE_API_KEY=\nnode gemini.js %*\n", encoding="utf-8")
        routing.refuse_paid_wrapper(str(shim), "gem_a")  # empty assignments are harmless: no exception
        shim.write_text("@echo off\nset OPENAI_API_KEY=sk-live\nnode x.js\n", encoding="utf-8")
        with self.assertRaises(OverflowError):
            routing.refuse_paid_wrapper(str(shim), "gem_a")

    def test_missing_cli_is_a_routing_skip_not_a_crash(self):
        self.cfg["accounts"]["gem_a"]["cmd"] = ["definitely-not-installed-xyz"]
        with self.assertRaises(OverflowError):
            self.run_cli()

    def test_route_falls_through_capped_account_to_next_and_logs_why(self):
        self.cfg["accounts"]["capped"] = {**self.cli, "cap": 0}
        self.cfg["policy"] = {"cheap": ["capped", "gem_a"]}
        cfg_path = self.root / "router.json"
        cfg_path.write_text(json.dumps(self.cfg), encoding="utf-8")
        a = argparse.Namespace(task=str(self.root / "t.md"), root=str(self.root), tier="cheap", private=False)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = routing.route_and_run(a, self.cfg, cfg_path, None, None)
        self.assertEqual(rc, 0)
        self.assertIn("got:do the thing", out.getvalue())
        self.assertIn("route: gem_a", err.getvalue())
        route = json.loads((self.root / "route.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(route["chosen"], "gem_a")
        self.assertEqual(route["skipped"][0]["account"], "capped")

    def test_route_reports_why_when_nothing_is_available(self):
        self.cfg["accounts"]["gem_a"]["cap"] = 0
        self.cfg["policy"] = {"cheap": ["gem_a"]}
        cfg_path = self.root / "router.json"
        a = argparse.Namespace(task=str(self.root / "t.md"), root=str(self.root), tier="cheap", private=False)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = routing.route_and_run(a, self.cfg, cfg_path, None, None)
        self.assertEqual(rc, 3)
        self.assertIn("no account available", out.getvalue())


class PaidCliLaneTest(unittest.TestCase):
    """A deliberately paid CLI lane (e.g. Vertex via a wrapper): own ledger, own budget, never silent."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "fake.py").write_text(FAKE_CLI, encoding="utf-8")
        self.lane = {"kind": "cli", "paid": True, "cmd": [sys.executable, str(self.root / "fake.py")],
                     "spend_log": "vertex.jsonl", "credit_usd": 0.10, "usd_per_request": 0.05}
        self.cfg = {"spend_log": "main.jsonl", "accounts": {"vertex": self.lane,
                    "sub": {"kind": "cli", "cmd": [sys.executable, str(self.root / "fake.py")]}}}

    def tearDown(self):
        self.tmp.cleanup()

    def run_lane(self, name="vertex"):
        acct = self.cfg["accounts"][name]
        log = routing.acct_log(self.cfg, acct, self.root)
        return routing.run_cli(self.cfg, name, "t", self.root, log, "p/t.md", self.root)

    def test_budget_is_enforced_on_estimates_and_rows_say_estimate(self):
        self.run_lane(); self.run_lane()
        with self.assertRaises(OverflowError) as cm:
            routing.check_cli(self.lane, "vertex", self.root / "vertex.jsonl")
        self.assertIn("estimate basis", str(cm.exception))
        rows = [json.loads(x) for x in (self.root / "vertex.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all(r["billing"] == "estimate" for r in rows))
        self.assertAlmostEqual(sum(r["usd"] for r in rows if r["kind"] == "settle"), 0.10)
        self.assertFalse((self.root / "main.jsonl").exists())  # nothing leaked into the other ledger

    def test_ledgers_are_independent_for_reliability(self):
        (self.root / "main.jsonl").write_text("{broken\n", encoding="utf-8")
        routing.read_ledger(self.root / "main.jsonl")  # flags the OTHER ledger
        self.run_lane()  # the paid lane is unaffected
        (self.root / "vertex.jsonl").write_text((self.root / "vertex.jsonl").read_text(encoding="utf-8") + "{broken\n", encoding="utf-8")
        with self.assertRaises(OverflowError) as cm:
            self.run_lane()
        self.assertIn("cannot be established", str(cm.exception))
        rc, out = self.run_cli_sub()
        self.assertEqual(rc, 0)  # a subscription lane keeps working

    def run_cli_sub(self):
        return routing.run_cli(self.cfg, "sub", "t", self.root, self.root / "main.jsonl", "p/t.md", self.root)

    def test_paid_wrapper_is_only_allowed_for_a_declared_paid_lane(self):
        if sys.platform != "win32":
            self.skipTest("uses a .cmd wrapper")
        shim = self.root / "vx.cmd"
        shim.write_text("@echo off\nset GOOGLE_GENAI_USE_VERTEXAI=true\necho vertex-ran\n", encoding="utf-8")
        shim.chmod(0o755)
        self.lane["cmd"] = [str(shim)]
        with self.assertRaises(OverflowError):  # paid but not allow_paid_wrapper: still refused
            routing.check_cli(self.lane, "vertex", self.root / "vertex.jsonl")
        self.lane["allow_paid_wrapper"] = True
        rc, out = self.run_lane()
        self.assertIn("vertex-ran", out)
        sub = self.cfg["accounts"]["sub"]; sub["cmd"] = [str(shim)]; sub["allow_paid_wrapper"] = True
        with self.assertRaises(SystemExit):  # a subscription lane may never carry the exemption
            routing.check_cli(sub, "sub", self.root / "main.jsonl")

    def test_paid_lane_needs_its_own_budget_fields(self):
        del self.lane["credit_usd"]
        with self.assertRaises(SystemExit):
            routing.check_cli(self.lane, "vertex", self.root / "vertex.jsonl")


class MeterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        (self.root / "meter.py").write_text(
            "import os, sys\nprint('Gemini Models\\tWeekly Limit Remaining\\t' + os.environ.get('PCT', '81') + '%')\n"
            "print('Other Models\\tWeekly Limit Remaining\\t5%')\n", encoding="utf-8")
        self.acct = {"kind": "cli", "cmd": [sys.executable, str(self.root / "meter.py")],
                     "meter": {"cmd": [sys.executable, str(self.root / "meter.py")], "match": "Gemini", "min_remaining_pct": 20}}
        self.addCleanup(self.tmp.cleanup)

    def test_meter_reads_only_matching_lines_and_enforces_floor(self):
        self.assertEqual(routing.meter_remaining(self.acct, "a", self.root), 81)  # the 5% "Other" line is ignored
        os.environ["PCT"] = "12"; self.addCleanup(os.environ.pop, "PCT", None)
        with self.assertRaises(OverflowError) as cm:
            routing.meter_remaining(self.acct, "a", self.root)
        self.assertIn("12% remaining", str(cm.exception))

    def test_unreadable_meter_blocks_instead_of_guessing(self):
        self.acct["meter"]["match"] = "NoSuchModel"
        with self.assertRaises(OverflowError):
            routing.meter_remaining(self.acct, "a", self.root)

    def test_home_env_may_be_a_list(self):
        (self.root / "fake.py").write_text("import os; print(os.environ.get('USERPROFILE'), os.environ.get('HOME'))\n", encoding="utf-8")
        cfg = {"spend_log": "s.jsonl", "accounts": {"x": {"kind": "cli", "cmd": [sys.executable, str(self.root / "fake.py")],
               "home": "h/x", "home_env": ["USERPROFILE", "HOME"]}}}
        rc, out = routing.run_cli(cfg, "x", "t", self.root, self.root / "s.jsonl", "p/t", self.root)
        self.assertEqual(out.split()[0], out.split()[1])
        self.assertTrue(out.split()[0].endswith("x"))


if __name__ == "__main__":
    unittest.main()
