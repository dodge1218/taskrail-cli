"""Nothing started costs nothing, a person reads the true reason, and unknown cost is counted once. Points of two outside reviews."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_dollar_budget import CLAUDE, FLAGS, REPO, Base, claude  # noqa: E402
from taskrail import money, router, usagefile  # noqa: E402

WRAP = [sys.executable, str(REPO / "taskrail" / "usage_wrap.py")]


class Reasons(Base):
    def status(self):
        return json.loads(self.cli("status", "--json", ok=0).stdout)

    def zero(self, r):
        s = self.status()
        self.assertEqual((s["cost"]["usd"], s["cost"]["counted_against_limit_usd"], s["cost"]["complete"], s["usage"]["tokens"]), (0.0, 0.0, True, 0), r.stdout + r.stderr)

    def shell(self, *argv):
        return self.cli("run", "--adapter", "shell", "--command", (subprocess.list2cmdline(argv).replace("\\", "/") if os.name == "nt" else shlex.join(argv)))

    def routed(self, *wrap):
        cfg = json.loads((self.home / "router.json").read_text())
        cfg["accounts"]["w"] = {"kind": "cli", "cmd": [*WRAP, *wrap]}
        (self.home / "router.json").write_text(json.dumps(cfg))
        (self.work / "t.md").write_text("x")
        return self.shell(sys.executable, "-m", "taskrail.router", "--task", "t.md", "--tier", "cheap", "--account", "w")

    # A. nothing started
    def test_a_refused_wrapper_under_the_router_costs_nothing(self):
        self.task("--max-usd", "4")
        r = self.routed("--format", "claude", "--", sys.executable, "-c", "pass")
        self.assertIn("name the model", r.stdout)
        self.zero(r)

    def test_a_program_that_does_not_exist_costs_nothing(self):
        self.task("--max-usd", "4")
        self.zero(self.shell(*WRAP, *CLAUDE, "--", "no-such-program-xyz"))
        self.zero(self.routed(*CLAUDE, "--", "no-such-program-xyz"))

    def test_bad_limits_on_the_command_line_start_nothing(self):
        self.task("--max-usd", "4")
        (self.work / "t.md").write_text("x")
        for bad in ("nan", "inf", "-1", "0"):
            for argv in ([*WRAP, "--max-usd=" + bad, *CLAUDE, "--", sys.executable, "-c", "pass"],
                         [sys.executable, "-m", "taskrail.router", "--task", "t.md", "--max-usd=" + bad]):
                r = subprocess.run(argv, cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60, **FLAGS)
                self.assertEqual(r.returncode, 2, (bad, r.stderr))
                self.assertNotIn("Traceback", r.stderr)
            self.assertNotIn("Traceback", self.cli("new", "x", "--max-usd=" + bad).stderr)
        self.zero(self.shell(*WRAP, "--max-usd=nan", *CLAUDE, "--", sys.executable, "-c", "pass"))

    # B. the true reason
    def test_no_model_and_no_price_are_not_a_used_up_limit(self):
        self.task("--max-usd", "4")
        for argv, remedy in ((["--format", "claude"], "--model NAME"), (["--format", "claude", "--model", "other"], "usd_per_1m")):
            r = self.shell(*WRAP, *argv, "--", sys.executable, "-c", "pass")
            s = self.status()
            self.assertIn("cannot price this worker", r.stdout)
            for text in (r.stdout, s["next_step"]):
                self.assertIn(remedy, text)
                self.assertNotIn("taskrail budget", text)
                self.assertNotIn("sed up", text)
            self.assertNotIn("limit_reached", s["last_run"])

    def test_exit_3_with_an_empty_balance_is_not_a_budget_stop(self):
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        w = "import json, os, sys\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write(json.dumps({'tokens': 5, 'usd': 4.0}))\nprint('turn limit')\nsys.exit(3)"
        r = self.run_worker(w)
        self.assertEqual(self.status()["last_run"]["ended"], "crashed")
        self.assertNotIn("STOPPED at the", r.stdout)
        self.assertIn("Also used up: the dollar limit", r.stdout)

    def test_the_workers_own_reason_goes_before_the_balance(self):
        self.task("--max-usd", "4", "--max-tokens", "1000")
        w = "import json, os, sys\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write(json.dumps({'tokens': 1500, 'usd': 4.0}))\nprint('STOPPED: task token budget exceeded')\nsys.exit(3)"
        r = self.run_worker(w)
        self.assertIn("STOPPED at the token limit", r.stdout)
        self.assertEqual(self.status()["last_run"]["ended"], "budget")

    def test_after_more_was_allowed_the_verdict_is_not_refused(self):
        self.task("--max-usd", "2", "--max-tokens", "100000000")
        self.run_worker(claude(2), *CLAUDE)
        self.run_worker(claude(1), *CLAUDE)
        self.assertIn("refused", self.status()["verdict"])
        self.cli("budget", "--max-tokens", "200000000", ok=0)  # not the limit that is used up
        self.assertIn("refused", self.status()["verdict"])
        self.cli("budget", "--max-usd", "9", ok=0)
        s = self.status()
        self.assertNotIn("refused", s["verdict"])
        self.assertIn("changed the limit", s["next_step"])
        self.assertNotIn("taskrail budget", s["next_step"])

    # C. counted once, and not called exact when it is not
    def late(self, reserved, first, later):
        d = self.d / "arts"
        run = d / "run-1"
        run.mkdir(parents=True)
        with mock.patch.dict(os.environ, {money.LIMIT: "5"}):
            w = money.Reporter(run / "usage.json")
            w.admit(5_000_000, reserved)
            if first:
                w.spent(first, "api")
            ex = {"budget": {"max_usd": 5}}
            money.book(ex, "run-1", run, {"status": "unreported", "tokens": None, "problem": None}, interrupted=True)
            before = money.used(ex)
            w.spent(later, "api")
            usagefile.late(ex["money"], d, money.FILE)
            usagefile.late(ex["money"], d, money.FILE)
        return before, money.used(ex), money.summary(ex)["usd"]

    def test_late_cost_uses_the_reservation_that_was_charged_for_it(self):
        self.assertEqual(self.late(None, 1.0, 2.0), (5_000_000, 5_000_000, 2.0))

    def test_late_cost_above_the_reservation_is_added(self):
        self.assertEqual(self.late(1_000_000, 0, 3.0), (1_000_000, 3_000_000, 3.0))

    def test_a_complete_late_report_releases_the_rest(self):
        for later in (2.0, 0.0):
            d = self.d / f"late{later}"
            (d / "run-1").mkdir(parents=True)
            with mock.patch.dict(os.environ, {money.LIMIT: "5"}):
                w = money.Reporter(d / "run-1" / "usage.json")
                w.admit(5_000_000, None)
                ex = {"budget": {"max_usd": 5}}
                money.book(ex, "run-1", d / "run-1", {"status": "unreported", "tokens": None, "problem": None}, interrupted=True)
                self.assertEqual(money.left(ex), 0)
                w.spent(later, "api")
                usagefile.late(ex["money"], d, money.FILE)
                self.assertEqual(money.left(ex), 0)  # it may still be at work
                w.done()
                for _ in range(2):
                    usagefile.late(ex["money"], d, money.FILE)
                    self.assertEqual(money.used(ex), int(later * 1e6))

    def test_a_second_worker_that_cost_nothing_leaves_no_unknown_cost(self):
        cfg = json.loads((self.home / "router.json").read_text())
        cfg["usd_per_1m"]["gift"] = {"in": 0, "out": 0, "cached": 0, "cache_write": 0}
        (self.work / "zero.py").write_text(claude(1, model="gift"))
        for name, used in (("gift", 100000), ("none", 0)):
            code = claude(1, model="gift") if used else "import json\nprint(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 0, 'output_tokens': 0}}))"
            (self.work / f"{name}.py").write_text(code)
            cfg["accounts"][name] = {"kind": "cli", "cmd": [*WRAP, "--format", "claude" if used else "codex", "--model", "gift", "--", sys.executable, f"{name}.py"]}
        (self.home / "router.json").write_text(json.dumps(cfg))
        (self.work / "t.md").write_text("x")
        (self.work / "both.py").write_text("import subprocess, sys\nfor n in ('gift', 'none', 'gift'):\n    subprocess.run([sys.executable, '-m', 'taskrail.router', '--task', 't.md', '--tier', 'cheap', '--account', n])\n")
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        r = self.shell(sys.executable, "both.py")
        s = self.status()
        self.assertEqual((s["cost"]["usd"], s["cost"]["counted_against_limit_usd"], s["cost"]["complete"], s["usage"]["complete"]), (0.0, 0.0, True, True), r.stdout + r.stderr)

    def openclaw(self, usage, *wrap, model="fake-1"):
        doc = {"result": {"meta": {"agentMeta": {"model": model, "usage": usage}}}}
        return self.run_worker(f"import json\nprint(json.dumps({doc!r}))", "--format", "openclaw", *wrap)

    def test_a_total_without_a_split_has_no_exact_price(self):
        self.task("--max-tokens", "100000000")
        self.openclaw({"total": 100000}, "--model", "fake-1")
        c = self.status()["cost"]
        self.assertEqual((c["usd"], c["complete"]), (None, False))
        self.assertEqual(self.status()["usage"]["tokens"], 100000)

    def test_a_missing_split_is_not_a_missing_price(self):
        self.task("--max-usd", "10", "--max-tokens", "100000000")
        r = self.openclaw({"total": 1000}, "--max-usd", "2")
        self.assertIn("not split into input and output", r.stdout)
        self.assertIn("Counted against the dollar limit for it: $2.00", r.stdout)
        self.assertNotIn("usd_per_1m", r.stdout)
        self.assertEqual(self.status()["cost"]["counted_against_limit_usd"], 2.0)

    def test_openclaw_names_its_model_and_its_share_is_judged_at_the_end(self):
        self.task("--max-usd", "4", "--max-tokens", "100000000")
        r = self.openclaw({"input": 0, "output": 200000, "total": 200000}, "--max-usd", "1")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("noticed after the worker's turn had ended", r.stdout)
        self.assertNotIn("did not finish", r.stdout)
        self.assertIn("Worker finished its turn, but went over the budget", r.stdout)
        self.assertNotIn("STOPPED", r.stdout)
        self.assertEqual(self.status()["last_run"]["ended"], "over")
        self.assertIn("finished its turn", self.status()["next_step"])
        self.assertEqual(self.status()["cost"]["usd"], 2.0)
        self.assertEqual(self.openclaw({"input": 0, "output": 1000, "total": 1000}).returncode, 0)

    def test_web_search_fees_are_reserved_and_bounded(self):
        import argparse, io
        with mock.patch.dict(os.environ, self.env, clear=True):
            ag = router.Agent(argparse.Namespace(root=str(self.work), account="main", tier="cheap", effort="low", allow=None, log=None, task="t.md", web=True, max_searches=7, max_usd=0.04))
        with self.assertRaisesRegex(OverflowError, "task dollar budget"):  # $0.01 for the tokens and $0.05 for five searches
            ag.call([], None, 300)
        ag.usd_cap, sent = None, []

        def send(req, timeout=None):
            sent.append(json.loads(req.data))
            return io.BytesIO(json.dumps({"id": "r", "output": [{"type": "web_search_call"}] * 5, "usage": {"input_tokens": 1, "output_tokens": 1}}).encode())
        with mock.patch("urllib.request.urlopen", side_effect=send):
            for _ in range(3):
                ag.call([], None, 300)
        self.assertEqual([b.get("max_tool_calls") for b in sent], [5, 2, None])

    def test_an_odd_billing_label_is_unknown(self):
        for odd in ([], {}, 5, "gift"):
            run = self.d / f"r{len(list(self.d.iterdir()))}"
            run.mkdir()
            (run / "usage_usd.json").write_text(json.dumps({"tokens": 1_000_000, "billing": odd}))
            ex = {"budget": {"max_usd": 5}}
            money.book(ex, "run-1", run, {"status": "unreported", "tokens": None, "problem": None})
            self.assertIn("whether it was billed is not known", money.line(ex))

    def test_different_ways_to_pay_become_mixed(self):
        a, b = money.Reporter(self.d / "usage.json"), money.Reporter(self.d / "usage.json")
        a.spent(1.0, "subscription"), b.spent(2.0, "api"), a.spent(1.5, "subscription")
        self.assertEqual((lambda x: (x["tokens"], x["billing"]))(json.loads((self.d / "usage_usd.json").read_text())), (3_500_000, "mixed"))

    # D. said before the start
    def test_run_says_what_the_limit_cannot_do(self):
        self.task("--max-usd", "4")
        r = self.run_worker("import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write('{\"tokens\": 0}')\nprint('ok')")
        self.assertEqual(r.returncode, 0)
        self.assertIn("the dollar limit cannot stop this worker", r.stderr)
        self.assertNotIn("cannot stop", self.run_worker(claude(1), *CLAUDE).stderr)
        self.assertIn("only when its turn has ended", self.run_worker("print(1)", "--format", "codex", "--model", "fake-1").stderr)


if __name__ == "__main__":
    unittest.main()
