"""What a limit of N dollars does when the work costs more. Deterministic workers and a fake provider; synthetic prices."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import router  # noqa: E402

FLAGS = {"creationflags": 0x08000000} if os.name == "nt" else {}
PRICES = {"fake-1": {"in": 1.0, "cached": 0.1, "cache_write": 1.25, "out": 10.0}}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.d = Path(t.name).resolve()
        self.home, self.work = self.d / "home", self.d / "work"
        self.home.mkdir(), self.work.mkdir()
        (self.home / "router.json").write_text(json.dumps({
            "usd_per_1m": PRICES, "max_output_tokens_per_call": 1000, "tiers": {"cheap": "fake-1"},
            "accounts": {"main": {"api_key_env": "FAKE_CRED", "limit": "none"}, "plain": {"kind": "cli", "cmd": [sys.executable, "-c", "print('ok')"]}}}), encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("TASKRAIL", "BENCH"))}
        self.env.update(TASKRAIL_HOME=str(self.home), TASKRAIL_AUTH_DIR=str(self.d / "auth"), PYTHONPATH=str(REPO), PYTHONIOENCODING="utf-8", TASKRAIL_ZEN="off", FAKE_CRED="x")

    def cli(self, *args, ok=None):
        r = subprocess.run([sys.executable, "-m", "taskrail.cli", *args], cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120, **FLAGS)
        if ok is not None:
            self.assertEqual(r.returncode, ok, r.stdout + r.stderr)
        return r

    def task(self, *limits):
        self.cli("init", ok=0)
        self.cli("new", "spend", "--check", "true", *limits, ok=0)
        self.cli("context", "--repo", ".", ok=0)

    def run_worker(self, code, *wrap):
        (self.work / "w.py").write_text(code, encoding="utf-8")
        cmd = [sys.executable, "w.py"]
        if wrap:
            cmd = [sys.executable, str(REPO / "taskrail" / "usage_wrap.py"), *wrap, "--", *cmd]
        return self.cli("run", "--adapter", "shell", "--command", subprocess.list2cmdline(cmd).replace("\\", "/"))

    def cost(self):
        return json.loads(self.cli("status", "--json", ok=0).stdout)["cost"]


def claude(calls, each_out=100_000, model="fake-1", pause=0.0):
    """A stream like Claude Code's: one event per model call, then the total."""
    return f"""
import json, time
open('calls.txt', 'w').close()
for i in range({calls}):
    open('calls.txt', 'a').write('x')
    print(json.dumps({{'type': 'assistant', 'message': {{'id': str(i), 'model': {model!r}, 'usage': {{'input_tokens': 0, 'output_tokens': {each_out}}}}}}}), flush=True)
    time.sleep({pause})
print(json.dumps({{'type': 'result', 'usage': {{'input_tokens': 0, 'output_tokens': {calls} * {each_out}}}}}), flush=True)
"""


CLAUDE = ("--format", "claude", "--model", "fake-1")


class TaskLimit(Base):
    def test_four_allowed_five_needed(self):  # one call costs $1
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        r = self.run_worker(claude(8, pause=0.7), *CLAUDE, "--billing", "api")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("STOPPED at the dollar limit", r.stdout)
        self.assertIn("Nothing of it is verified yet", r.stdout)
        self.assertNotIn("CRASHED", r.stdout)
        s = self.cli("status", ok=0).stdout
        self.assertIn("verdict: stopped at the budget, over budget", s)
        self.assertIn("--max-usd N", s)
        c = self.cost()
        self.assertEqual((c["usd"], c["limit_usd"], c["complete"], c["billing"]), (5.0, 4.0, False, "api"))  # noticed after the call that passed it
        self.assertLess(len((self.work / "calls.txt").read_text()), 8)
        again = self.run_worker(claude(1), *CLAUDE)
        self.assertEqual(again.returncode, 2)
        self.assertIn("dollar budget exhausted", again.stdout + again.stderr)
        self.assertIn("taskrail budget", again.stdout + again.stderr)
        self.cli("budget", "--max-usd", "7", ok=0)
        self.assertEqual(self.run_worker(claude(1), *CLAUDE, "--billing", "api").returncode, 0)
        self.assertEqual(self.cost()["usd"], 6.0)

    def test_enough_money(self):
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        r = self.run_worker(claude(3), *CLAUDE, "--billing", "subscription")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("$3.00 of $4.00 (not billed: covered by a subscription", r.stdout)
        self.assertNotIn("BUDGET", r.stdout)
        self.assertTrue(self.cost()["complete"])

    def test_how_it_is_paid_is_not_guessed(self):
        self.task()
        self.assertIn("whether it was billed is not known", self.run_worker(claude(1), *CLAUDE).stdout)

    def test_unknown_price_is_no_amount_and_with_a_limit_no_start(self):
        self.task()
        self.assertEqual(self.run_worker(claude(1, model="other"), "--format", "claude").returncode, 0)
        self.assertIsNone(self.cost()["usd"])
        self.cli("budget", "--max-usd", "4", ok=0)
        self.cli("new", "second", "--check", "true", "--max-usd", "4", ok=0)
        self.cli("context", "--repo", ".", ok=0)
        (self.work / "calls.txt").unlink()
        for extra, say in (((), "name the model"), (("--model", "other"), "no price is known")):
            r = self.run_worker(claude(1), "--format", "claude", *extra)
            self.assertNotEqual(r.returncode, 0)
            err = "".join(p.read_text(encoding="utf-8") for p in self.work.rglob("stderr.txt"))
            self.assertIn(say, err)
        self.assertFalse((self.work / "calls.txt").exists())
        self.assertEqual((self.cost()["usd"], self.cost()["complete"]), (0.0, True))

    def test_a_cheaper_named_model_does_not_hide_an_unpriced_one(self):
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        r = self.run_worker(claude(6, model="other", pause=0.7), *CLAUDE)
        self.assertIn("no price is known for what it used (other)", r.stdout)
        self.assertLess(len((self.work / "calls.txt").read_text()), 6)

    def two_at_once(self, *share):
        (self.work / "a.py").write_text(claude(2, pause=1.0), encoding="utf-8")
        cmd = [sys.executable, str(REPO / "taskrail" / "usage_wrap.py"), *CLAUDE, *share, "--", sys.executable, "a.py"]
        return self.run_worker(f"import subprocess, sys\np = [subprocess.Popen({cmd!r}) for _ in range(2)]\nsys.exit(max(x.wait() for x in p))")

    def test_two_cli_workers_at_once_need_shares(self):
        self.task("--max-usd", "4.5", "--max-tokens", "1000000")
        r = self.two_at_once()
        self.assertIn("another worker of the same run had reserved what was left", r.stdout)
        self.assertIn("--max-usd N", r.stdout)
        self.assertEqual(self.cost()["usd"], 2.0)

    def test_two_cli_workers_with_shares_run_together(self):
        self.task("--max-usd", "4.5", "--max-tokens", "1000000")
        r = self.two_at_once("--max-tokens", "300000", "--max-usd", "2.1")
        self.assertEqual((r.returncode, self.cost()["usd"], self.cost()["complete"]), (0, 4.0, True), r.stdout + r.stderr)

    def test_a_share_stops_its_worker(self):
        self.task("--max-usd", "4.5", "--max-tokens", "100000000")
        r = self.run_worker(claude(6, pause=0.7), *CLAUDE, "--max-usd", "1.5")
        self.assertEqual((r.returncode, self.cost()["usd"]), (2, 2.0), r.stdout + r.stderr)

    def test_a_time_limit_is_not_called_a_dollar_limit(self):
        self.task("--max-usd", "4", "--max-minutes", "0.05")
        r = self.run_worker("import time\ntime.sleep(60)", "--format", "codex", "--model", "fake-1")
        self.assertIn("STOPPED at the time limit. Also used up: the dollar limit: not known", r.stdout)

    def test_a_late_unpriced_model_leaves_a_lower_bound(self):
        self.task("--max-tokens", "100000000")
        code = claude(1).replace("print(json.dumps({'type': 'result'", "print(json.dumps({'type': 'assistant', 'message': {'id': 'z', 'model': 'other', 'usage': {'input_tokens': 0, 'output_tokens': 5}}}), flush=True)\nprint(json.dumps({'type': 'result'")
        self.assertIn("'other'", code)
        self.run_worker(code.replace("1 * 100000", "100005"), "--format", "claude")
        self.assertEqual((self.cost()["usd"], self.cost()["complete"]), (1.0, False))

    def test_a_cut_off_worker_uses_up_what_it_had_reserved(self):
        self.task("--max-usd", "4", "--max-tokens", "100000000", "--max-minutes", "0.05")
        self.run_worker(claude(2, pause=30), *CLAUDE, "--billing", "subscription")
        c = self.cost()
        self.assertEqual((c["usd"], c["complete"], c["counted_against_limit_usd"]), (1.0, False, 4.0))

    def test_a_wrapper_uses_its_limit_also_without_a_task(self):
        (self.work / "w.py").write_text(claude(6, pause=0.7), encoding="utf-8")
        r = subprocess.run([sys.executable, str(REPO / "taskrail" / "usage_wrap.py"), *CLAUDE, "--max-usd", "1.5", "--", sys.executable, "w.py"], cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60, **FLAGS)
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("dollar budget exceeded", r.stderr)

    def test_a_damaged_price_is_no_price(self):
        for bad in (None, -1, "x", float("nan")):
            cfg = json.loads((self.home / "router.json").read_text())
            cfg["usd_per_1m"]["fake-1"]["cached"] = bad
            (self.home / "router.json").write_text(json.dumps(cfg))
            with mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(self.home)}):
                from taskrail import money
                self.assertIsNone(money.price("fake-1"), bad)

    def test_too_little_left_to_start(self):
        self.task("--max-usd", "0.004")  # 5,000 input tokens cost $0.005
        r = self.run_worker(claude(1), *CLAUDE)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.work / "calls.txt").exists())
        self.assertEqual(self.cost()["usd"], 0.0)

    def test_codex_is_noticed_only_at_the_end(self):
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        r = self.run_worker("import json\nprint(json.dumps({'type':'turn.started'}))\nopen('done.txt','w').close()\n"
                            "print(json.dumps({'type':'turn.completed','usage':{'input_tokens':0,'output_tokens':900000}}))", "--format", "codex", "--model", "fake-1")
        self.assertTrue((self.work / "done.txt").exists())
        self.assertIn("OVER BUDGET", r.stdout)
        self.assertEqual((self.cost()["usd"], self.cost()["complete"]), (9.0, True))

    def test_no_report_uses_up_the_dollar_limit(self):
        self.task("--max-usd", "4")
        r = self.run_worker("print('did something')")
        self.assertIn("not known", r.stdout)
        self.assertIsNone(self.cost()["usd"])
        self.assertIn("dollar budget exhausted", "".join(self.run_worker("print(1)").stdout))

    def test_a_script_that_uses_no_model_costs_nothing(self):
        self.task("--max-usd", "4")
        r = self.run_worker("import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write('{\"tokens\": 0}')\nprint('ok')")
        self.assertEqual((r.returncode, self.cost()["usd"], self.cost()["complete"]), (0, 0.0, True), r.stdout + r.stderr)

    def test_limits_are_changed_by_a_person(self):
        self.task("--max-usd", "4")
        self.env["TASKRAIL_CONTEXT"] = "worker"
        self.assertNotEqual(self.cli("budget", "--max-usd", "9").returncode, 0)
        self.env.pop("TASKRAIL_CONTEXT")
        self.assertEqual(self.cost()["limit_usd"], 4.0)
        for bad in ("0", "-1", "nan"):
            self.assertNotEqual(self.cli("budget", "--max-usd", bad).returncode, 0, bad)

    def test_an_overrun_stands_next_to_the_verdict(self):
        self.cli("init", ok=0)
        self.cli("new", "small", "--check-command", f'"{sys.executable}" -c "pass"'.replace("\\", "/"), "--max-tokens", "300", ok=0)
        self.cli("context", "--repo", ".", ok=0)
        w = "import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write('{\"tokens\": 378}')\nprint('ok')"
        want = "OVER BUDGET: 378 of 300 tokens used, 78 more than allowed"
        run = self.run_worker(w)
        self.assertEqual(run.returncode, 0)
        self.assertIn(want, run.stdout)
        proof = self.cli("proof", "--check-acceptance", "--strict", ok=0)  # correct work is not called failed
        lines = proof.stdout.splitlines()
        at = next(i for i, x in enumerate(lines) if x.startswith("Verification: verified"))
        self.assertTrue(lines[at + 1].startswith(want), proof.stdout)
        self.assertIn(want, self.cli("status", ok=0).stdout)
        over = {"tokens": {"used": 378, "limit": 300}}
        self.assertEqual(json.loads(self.cli("status", "--json", ok=0).stdout)["over_budget"], over)
        self.assertEqual(json.loads(next(self.work.rglob("proof.json")).read_text(encoding="utf-8"))["over_budget"], over)
        self.assertEqual(json.loads(next(self.work.rglob("run.json")).read_text(encoding="utf-8"))["over_budget"], over)

    def test_the_token_message_names_a_command_that_exists(self):
        self.task("--max-tokens", "100")
        w = "import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write('{\"tokens\": 150}')\nprint('ok')"
        self.assertIn("OVER BUDGET: 150 of 100 tokens used, 50 more than allowed", self.run_worker(w).stdout)
        self.assertIn("taskrail budget", self.run_worker(w).stdout)
        self.cli("budget", "--max-tokens", "1000", ok=0)
        self.assertEqual(self.run_worker(w).returncode, 0)


class Reply(io.BytesIO):
    pass


class Router(Base):
    def agent(self, **kw):
        a = dict(root=str(self.work), account="main", tier="cheap", effort="low", allow=None, log=None, task="t.md", web=False)
        with mock.patch.dict(os.environ, self.env, clear=True):
            return router.Agent(types.SimpleNamespace(**{**a, **kw}))

    def call(self, ag, out=1000, fail=None, wait=None):
        def send(req, timeout=None):
            if wait:
                wait()
            if fail:
                raise fail
            return Reply(json.dumps({"id": "r", "output": [], "usage": {"input_tokens": 100, "output_tokens": out}}).encode())
        with mock.patch("urllib.request.urlopen", side_effect=send):
            return ag.call([], None, 300)

    def test_a_call_that_may_not_fit_is_not_sent(self):  # a call reserves 1000 output tokens ($0.01) and 100 input tokens
        ag = self.agent(max_usd=0.035)
        for _ in range(3):
            self.call(ag)
        with self.assertRaisesRegex(OverflowError, "task dollar budget"):
            self.call(ag)
        self.assertEqual(ag.used["calls"], 3)
        self.assertLessEqual(ag.used["usd"], 0.035)

    def test_two_workers_share_the_limit(self):
        self.env.update(TASKRAIL_USAGE_FILE=str(self.d / "usage.json"), TASKRAIL_MAX_USD="0.015")
        one, two, gate, sent = self.agent(), self.agent(), threading.Event(), threading.Event()
        t = threading.Thread(target=lambda: self.call(one, wait=lambda: (sent.set(), gate.wait(20))))
        t.start()
        self.assertTrue(sent.wait(20))
        with self.assertRaisesRegex(OverflowError, "task dollar budget.*reserved"):
            two.call([], None, 300)
        gate.set()
        t.join()
        self.assertEqual(json.loads((self.d / "usage_usd.json").read_text())["tokens"], 10_100)

    def test_a_retry_counts_the_lost_call(self):
        ag = self.agent(max_usd=0.025)
        with self.assertRaises(TimeoutError):
            self.call(ag, fail=TimeoutError("read timed out"))
        self.call(ag, out=10)
        with self.assertRaisesRegex(OverflowError, "task dollar budget"):
            self.call(ag), self.call(ag)

    def test_a_cli_account_without_a_cost_is_refused_under_a_dollar_limit(self):
        self.env["TASKRAIL_MAX_USD"] = "4"
        (self.work / "t.md").write_text("x")
        r = subprocess.run([sys.executable, "-m", "taskrail.router", "--task", "t.md", "--tier", "cheap", "--account", "plain"], cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60, **FLAGS)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("dollar limit", r.stdout)

    def test_a_cli_account_that_reports_only_tokens_is_not_free(self):
        cfg = json.loads((self.home / "router.json").read_text())
        cfg["accounts"]["own"] = {"kind": "cli", "usage_format": "self", "cmd": [sys.executable, "-c", "import os; open(os.environ['TASKRAIL_USAGE_FILE'], 'w').write('{\"tokens\": 9000}'); print('ok')"]}
        (self.home / "router.json").write_text(json.dumps(cfg))
        self.task("--max-usd", "4")
        (self.work / "t.md").write_text("x")
        cmd = subprocess.list2cmdline([sys.executable, "-m", "taskrail.router", "--task", "t.md", "--tier", "cheap", "--account", "own"]).replace("\\", "/")
        r = self.cli("run", "--adapter", "shell", "--command", cmd, ok=None)
        self.assertIn("Worker tokens reported for this task so far: 9000", r.stdout, r.stderr)
        self.assertEqual((self.cost()["usd"], self.cost()["counted_against_limit_usd"]), (None, 4.0))

    def test_the_routers_own_limit_is_not_ignored_for_a_cli_account(self):
        (self.work / "t.md").write_text("x")
        r = subprocess.run([sys.executable, "-m", "taskrail.router", "--task", "t.md", "--tier", "cheap", "--account", "plain", "--max-usd", "1"], cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60, **FLAGS)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
