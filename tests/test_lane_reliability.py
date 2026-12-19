"""Lane reliability: exec timeout kills the tree, silent CLI output is a failure, auth failures are remembered,
onboard never says OK for an unverified lane, file-tools-only note reaches the CLI."""
from __future__ import annotations

import json, pathlib, sys, tempfile, time, types, unittest

from taskrail import onboard, pools, routing
from taskrail.router import Agent

FAKE = ("import sys\n"
        "t = sys.stdin.read()\n"
        "mode = open(sys.argv[1]).read().strip()\n"
        "if mode == 'silent': sys.exit(0)\n"
        "if mode == 'auth': sys.stderr.write('Error: project_token_login_failed\\n'); sys.exit(1)\n"
        "if mode == 'auth401': sys.stderr.write('HTTP 401 Unauthorized\\n'); sys.exit(1)\n"
        "print('ok:' + t)\n")


class ExecTimeout(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.stub = types.SimpleNamespace(root=pathlib.Path(d))

    def test_timeout_kills_process_tree_and_returns_124(self):
        t0 = time.time()
        rc, out, err = Agent._exec(self.stub, "(sleep 60 &) ; sleep 60", 2)
        self.assertEqual(rc, 124)
        self.assertIn("timed out", err)
        self.assertLess(time.time() - t0, 30)

    def test_child_gets_no_stdin(self):
        rc, out, err = Agent._exec(self.stub, "cat; echo done", 20)
        self.assertEqual(rc, 0)
        self.assertIn("done", out)


class LaneBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "fake.py").write_text(FAKE, encoding="utf-8")
        self.mode = self.root / "mode.txt"; self.mode.write_text("good")
        self.log = self.root / "spend.jsonl"
        self.acct = {"kind": "cli", "cmd": [sys.executable, str(self.root / "fake.py"), str(self.mode)]}
        self.cfg = {"spend_log": "spend.jsonl", "policy": {"cheap": ["lane"]}, "accounts": {"lane": dict(self.acct)}}

    def run_lane(self, mode):
        self.mode.write_text(mode)
        return routing.run_cli(self.cfg, "lane", "TASKTEXT", self.root, self.log, "p/t.md", self.root)

    def rows(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]


class SilentOutput(LaneBase):
    def test_exit0_empty_stdout_is_failure_70_not_ok(self):
        rc, out = self.run_lane("silent")
        self.assertEqual(rc, 70)
        settle = [r for r in self.rows() if r["kind"] == "settle"][0]
        self.assertTrue(settle["silent"]); self.assertEqual(settle["exit"], 70)
        self.assertFalse(pools.verified(pools.load(self.root), "lane"))

    def test_whitespace_only_is_silent(self):
        self.cfg["accounts"]["lane"]["cmd"] = [sys.executable, "-c", "print('   ')"]
        rc, _ = routing.run_cli(self.cfg, "lane", "t", self.root, self.log, "p/t.md", self.root)
        self.assertEqual(rc, 70)

    def test_normal_output_is_success_and_marks_verified(self):
        rc, out = self.run_lane("good")
        self.assertEqual(rc, 0); self.assertIn("ok:TASKTEXT", out)
        self.assertNotIn("silent", [r for r in self.rows() if r["kind"] == "settle"][0])
        self.assertTrue(pools.verified(pools.load(self.root), "lane"))


class AuthFailure(LaneBase):
    def test_auth_failure_is_recorded_skipped_and_cleared_by_success(self):
        for mode in ("auth", "auth401"):
            rc, _ = self.run_lane(mode)
            self.assertEqual(rc, 1)
            ok, skipped = routing.eligible(self.cfg, "cheap", state=pools.load(self.root))
            self.assertEqual(ok, [])
            self.assertTrue(skipped[0][1].startswith("auth failed"), skipped)
            pools.mark_ok(self.root, "lane")  # reset between sub-cases
        self.run_lane("auth")
        pools.mark_ok(self.root, "lane")  # a later successful run
        ok, _ = routing.eligible(self.cfg, "cheap", state=pools.load(self.root))
        self.assertEqual(ok, ["lane"])

    def test_401_inside_a_successful_run_is_not_an_auth_failure(self):
        self.cfg["accounts"]["lane"]["cmd"] = [sys.executable, "-c", "print('fixed bug 401 handler')"]
        rc, _ = routing.run_cli(self.cfg, "lane", "t", self.root, self.log, "p/t.md", self.root)
        self.assertEqual(rc, 0)
        self.assertFalse(pools.auth_failed(pools.load(self.root), "lane"))

    def test_patterns(self):
        for t in ("project_token_login_failed", "You are Not Logged In", "login required", "status 401", "Unauthorized"):
            self.assertTrue(pools.looks_auth_failure(1, t), t)
        self.assertFalse(pools.looks_auth_failure(0, "401"))
        self.assertFalse(pools.looks_auth_failure(1, "port 14010 busy"))


class OnboardHonesty(LaneBase):
    def zcfg(self):
        cfg = {"accounts": {"z": {"kind": "cli", "cmd": [sys.executable, "-c", "pass"]}}}
        return cfg

    def test_unprobeable_lane_is_unverified_until_a_run_succeeds(self):
        cfg = self.zcfg()
        st = onboard.lane_status(cfg, "z", self.root)
        self.assertEqual(st["state"], "unverified")
        self.assertIn("UNVERIFIED", onboard.render([st]))
        self.assertNotIn("[ OK ]", onboard.render([st]))
        pools.mark_ok(self.root, "z")
        self.assertEqual(onboard.lane_status(cfg, "z", self.root)["state"], "ok")

    def test_auth_failed_lane_is_not_ready_with_reason(self):
        cfg = self.zcfg()
        pools.mark_ok(self.root, "z")
        pools.mark_auth_failed(self.root, "z", "project_token_login_failed")
        st = onboard.lane_status(cfg, "z", self.root)
        self.assertEqual(st["state"], "no"); self.assertIn("project_token_login_failed", st["account"])
        pools.mark_ok(self.root, "z")
        self.assertEqual(onboard.lane_status(cfg, "z", self.root)["state"], "ok")


class FileToolsNote(LaneBase):
    def test_note_is_appended_to_task_text_only_for_that_lane(self):
        self.cfg["accounts"]["lane"]["file_tools_only_note"] = "ONLY-FILE-TOOLS"
        _, out = self.run_lane("good")
        self.assertIn("TASKTEXT", out); self.assertIn("ONLY-FILE-TOOLS", out)
        self.cfg["accounts"]["lane"].pop("file_tools_only_note")
        _, out = self.run_lane("good")
        self.assertNotIn("ONLY-FILE-TOOLS", out)


if __name__ == "__main__":
    unittest.main()


class RunTreeTests(unittest.TestCase):
    def test_timeout_kills_grandchildren_and_returns_promptly(self):
        import subprocess, sys, time
        from taskrail.shell import run_tree
        code = ("import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
                "time.sleep(300)\n")
        t = time.time()
        with self.assertRaises(subprocess.TimeoutExpired):
            run_tree([sys.executable, "-c", code], timeout=2)
        self.assertLess(time.time() - t, 25)

    def test_normal_run_returns_output_and_exit_code(self):
        import sys
        from taskrail.shell import run_tree
        p = run_tree([sys.executable, "-c", "import sys; print(sys.stdin.read().upper()); sys.exit(3)"], input="abc", timeout=30)
        self.assertEqual((p.returncode, p.stdout.strip()), (3, "ABC"))
