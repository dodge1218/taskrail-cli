from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from taskrail import pools, routing

FAKE_SSH = (
    "import subprocess, sys\n"
    "# argv: fake_ssh.py HOST REMOTE_COMMAND  (runs the command locally, as ssh would on the host)\n"
    "p = subprocess.run(['sh', '-c', sys.argv[2]], stdin=sys.stdin, capture_output=True, text=True)\n"
    "sys.stdout.write(p.stdout); sys.stderr.write(p.stderr); sys.exit(p.returncode)\n"
)


class PoolOrderTest(unittest.TestCase):
    def test_least_recently_used_first_and_cooling_last(self):
        st = {"accounts": {"a": {"lastUsed": 100}, "b": {"lastUsed": 50}, "c": {"lastUsed": 10, "cooldownUntil": 10**12}}}
        self.assertEqual(pools.order(["a", "b", "c"], st, at=200), ["b", "a", "c"])

    def test_untouched_accounts_keep_config_order(self):
        self.assertEqual(pools.order(["x", "y", "z"], {"accounts": {}}, at=1), ["x", "y", "z"])

    def test_pool_expands_in_policy_and_cooldown_is_reported(self):
        cfg = {"pools": {"gem": ["g1", "g2"]}, "policy": {"cheap": ["free", "gem"]},
               "accounts": {"free": {}, "g1": {}, "g2": {}}}
        st = {"accounts": {"g1": {"lastUsed": 5}, "g2": {"lastUsed": 9}}}
        ok, _ = routing.eligible(cfg, "cheap", state=st)
        self.assertEqual(ok, ["free", "g1", "g2"])
        st["accounts"]["g1"]["cooldownUntil"] = pools.now_s() + 600
        st["accounts"]["g1"]["reason"] = "quota"
        ok, skipped = routing.eligible(cfg, "cheap", state=st)
        self.assertEqual(ok, ["free", "g2"]); self.assertIn("cooling down", skipped[0][1])

    def test_an_account_named_like_a_pool_is_not_expanded(self):
        cfg = {"pools": {"x": ["a"]}, "policy": {"cheap": ["x"]}, "accounts": {"x": {}, "a": {}}}
        self.assertEqual(routing.eligible(cfg, "cheap")[0], ["x"])

    def test_limit_detection(self):
        self.assertTrue(pools.looks_limited(1, "Error: quota exceeded, try again later"))
        self.assertTrue(pools.looks_limited(1, "HTTP 429"))
        self.assertFalse(pools.looks_limited(0, "quota"))
        self.assertFalse(pools.looks_limited(1, "syntax error in your task"))


class PoolStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_backoff_doubles_and_success_clears(self):
        with mock.patch.object(pools, "now_s", return_value=1000.0):
            pools.mark_limited(self.home, "a", "quota")
            first = pools.load(self.home)["accounts"]["a"]["cooldownUntil"] - 1000
            pools.mark_limited(self.home, "a", "quota")
            second = pools.load(self.home)["accounts"]["a"]["cooldownUntil"] - 1000
            self.assertEqual(second, 2 * first)
            pools.mark_ok(self.home, "a")
            self.assertFalse(pools.cooling(pools.load(self.home), "a", at=1001))

    def test_state_file_holds_no_secrets_only_counters(self):
        pools.mark_used(self.home, "a"); pools.mark_limited(self.home, "a", "quota")
        d = json.loads((self.home / "route_state.json").read_text(encoding="utf-8"))
        self.assertEqual(set(d["accounts"]["a"]), {"lastUsed", "failures", "cooldownUntil", "reason"})


@unittest.skipUnless(shutil.which("sh"), "needs a POSIX sh to emulate the remote host")
class RemoteLaneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        fake = self.home / "fake_ssh.py"; fake.write_text(FAKE_SSH, encoding="utf-8")
        patcher = mock.patch.object(routing, "ssh_argv", lambda host, cmd: [sys.executable, str(fake), host, cmd])
        patcher.start(); self.addCleanup(patcher.stop)

    def run_lane(self, acct, task="hello task", env=None):
        cfg = {"accounts": {"r": acct}}
        with mock.patch.dict(os.environ, env or {}):
            return routing.run_cli(cfg, "r", task, str(self.home), self.home / "s.jsonl", "t", self.home)

    def test_task_text_reaches_the_remote_cli_on_stdin(self):
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "cmd": ["cat"]})
        self.assertEqual((rc, out.strip()), (0, "hello task"))

    def test_task_file_and_dir_placeholders_become_remote_temp_paths(self):
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "cmd": ["sh", "-c", 'cat "$1"; test -d "$2" && echo dirok', "x", "{task_file}", "{task_dir}"]})
        self.assertEqual(rc, 0); self.assertIn("hello task", out); self.assertIn("dirok", out)

    def test_remote_temp_dir_is_removed_afterwards(self):
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "cmd": ["sh", "-c", "pwd"]})
        self.assertEqual(rc, 0)
        self.assertEqual(subprocess.run(["sh", "-c", f"test -d '{out.strip()}'"]).returncode, 1)

    def test_secrets_and_vertex_switches_are_scrubbed_on_the_remote_side(self):
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "cmd": ["sh", "-c", "echo k=[$MY_API_KEY] v=[$GOOGLE_GENAI_USE_VERTEXAI] t=[$MY_TOKEN] ok=[$HARMLESS]"]},
                                env={"MY_API_KEY": "sk-secret", "GOOGLE_GENAI_USE_VERTEXAI": "true", "MY_TOKEN": "tok", "HARMLESS": "yes"})
        self.assertEqual(out.strip(), "k=[] v=[] t=[] ok=[yes]")

    def assert_stops(self, beat, what, within=20):
        """`beat` grows while the remote command lives."""
        end = time.monotonic() + within
        while time.monotonic() < end:
            a = beat.stat().st_size; time.sleep(1.2)
            left = subprocess.run(["ps", "-A", "-o", "args="], capture_output=True, text=True).stdout.count(beat.as_posix()) if sys.platform == "linux" else 0
            if beat.stat().st_size == a and not left:  # neither the command nor the guard's own watchers
                return
        self.fail(what)

    def beating(self, *extra):
        beat = self.home / "beat"
        script = f"while :; do echo x >> '{beat.as_posix()}'; sleep 0.2; done"
        return beat, {"cmd": ["sh", "-c", script + "".join(extra)]}

    def wait_for(self, beat):
        end = time.monotonic() + 20
        while not (beat.exists() and beat.stat().st_size):
            self.assertLess(time.monotonic(), end, "the remote command never started"); time.sleep(0.05)

    def test_a_time_limit_also_stops_the_command_on_the_host(self):
        beat, acct = self.beating()
        with self.assertRaises(subprocess.TimeoutExpired):
            routing.remote_run("box1", acct, "t", 3)
        self.assertTrue(beat.exists()); self.assert_stops(beat, "still running on the host after the time limit")

    def test_the_command_on_the_host_stops_when_taskrail_is_killed(self):
        beat, acct = self.beating()
        code = ("import json, sys\nfrom taskrail import routing\n"
                "routing.ssh_argv = lambda h, c: [sys.executable, sys.argv[1], h, c]\n"
                "routing.remote_run('box1', json.loads(sys.argv[2]), 't', 120)\n")
        root = str(Path(routing.__file__).resolve().parents[1])
        p = subprocess.Popen([sys.executable, "-c", code, str(self.home / "fake_ssh.py"), json.dumps(acct)],
                             env={**os.environ, "PYTHONPATH": root}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.wait_for(beat)
        finally:
            p.kill(); p.wait()
        self.assert_stops(beat, "still running on the host after TaskRail was killed")

    @unittest.skipUnless(sys.platform == "linux", "needs setsid and ps on the emulated host")
    def test_children_of_the_command_stop_too(self):
        beat, acct = self.beating()
        loop = acct["cmd"][2]
        for name, cmd in (("after a time limit", 'setsid sh -c "$0" & wait'), ("after a normal end", 'sh -c "$0" >/dev/null 2>&1 & sleep 1'),
                          ("detached, after a time limit", '(setsid sh -c "$0" &); sleep 60'),
                          ("deaf to the first signal", 'trap "" TERM; sh -c "$0"')):
            with self.subTest(name):
                beat.unlink(missing_ok=True)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    routing.remote_run("box1", {"cmd": ["sh", "-c", cmd, loop]}, "t", 3)
                self.assertTrue(beat.exists()); self.assert_stops(beat, name)

    def test_the_host_stops_by_itself_when_the_connection_is_lost_silently(self):
        beat, acct = self.beating()
        script = routing.remote_script(acct, 1, 2)
        p = subprocess.Popen(["sh", "-c", script], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            p.stdin.write(b"t"); p.stdin.flush()  # and the input stays open
            p.wait(30); self.assertTrue(beat.exists()); self.assert_stops(beat, "no limit on the host")
        finally:
            p.stdin.close(); p.kill(); p.wait()

    def test_the_task_arrives_byte_for_byte_and_a_cut_one_never_runs(self):
        task = "gr\u00fc\u00df \u4e2d\n" * 40000
        p = routing.remote_run("box1", {"cmd": ["sh", "-c", "wc -c"]}, task, 60)
        self.assertEqual((p.returncode, int(p.stdout)), (0, len(task.encode("utf-8"))))
        done = subprocess.run(["sh", "-c", routing.remote_script({"cmd": ["echo", "ran"]}, 10, 60)], input=b"short", capture_output=True)
        self.assertEqual((done.returncode, done.stdout), (97, b""))

    @unittest.skipUnless(sys.platform == "linux", "reads /proc")
    def test_the_command_keeps_normal_interrupt_handling(self):
        p = routing.remote_run("box1", {"cmd": ["grep", "SigIgn", "/proc/self/status"]}, "t", 60)
        self.assertEqual(int(p.stdout.split()[1], 16) & 0b110, 0, p.stdout)  # SIGINT, SIGQUIT not ignored

    def test_the_exit_code_of_the_command_comes_back(self):
        self.assertEqual(routing.remote_run("box1", {"cmd": ["sh", "-c", "echo e >&2; exit 7"]}, "t", 60).returncode, 7)

    def test_env_set_is_applied_after_the_scrub(self):
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "env_set": {"GOOGLE_GENAI_USE_GCA": "true"},
                                 "cmd": ["sh", "-c", "echo gca=[$GOOGLE_GENAI_USE_GCA]"]})
        self.assertEqual(out.strip(), "gca=[true]")

    def test_task_text_with_shell_metacharacters_is_not_interpreted(self):
        evil = "'; touch /tmp/pwned_by_task; echo \"$(id)\" `id` $HOME"
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "cmd": ["cat"]}, task=evil)
        self.assertEqual(out.strip(), evil)

    def test_remote_lane_cannot_be_paid_and_host_must_be_a_plain_alias(self):
        with self.assertRaises(SystemExit):
            routing.host_of({"host": "box1", "paid": True}, "r")
        for bad in ("box1; rm -rf /", "-oProxyCommand=x", "a b", ""):
            with self.assertRaises(SystemExit):
                routing.host_of({"host": bad}, "r")

    def test_rate_limit_output_puts_the_lane_in_cooldown_without_fallthrough(self):
        rc, out = self.run_lane({"kind": "cli", "host": "box1", "cmd": ["sh", "-c", "echo 'quota exceeded' >&2; exit 1"]})
        self.assertEqual(rc, 1)
        self.assertTrue(pools.cooling(pools.load(self.home), "r"))


if __name__ == "__main__":
    unittest.main()
