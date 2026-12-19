from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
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
