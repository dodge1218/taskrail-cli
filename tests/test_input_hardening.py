"""Tool environment, damaged records and limits of the MCP server; synthetic data only.

1. the router's shell tool must not hand a model-written command the provider key, whatever the key variable is called;
2. one malformed attestation line must not crash verify, status or approve, nor be counted as evidence;
3. an MCP client's authored checks are labelled, its `repo` is confined to the server's workspace, and a hung tool call is
   stopped instead of blocking the server loop.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from taskrail import boundary, mcp_server, verify  # noqa: E402

KEY = "synthetic-test-key-not-real"
DUMMY = "dummy-not-a-key-9f3a"


def cli(args, cwd, env_extra=None, drop=()):
    env = {k: v for k, v in os.environ.items() if k not in ("TASKRAIL_CONTEXT", "TASKRAIL_SEAL_KEY", "TASKRAIL_SEAL_KEY_FILE", "TASKRAIL_SEAL_DIR", *drop)}
    env.update({"PYTHONIOENCODING": "utf-8", "TASKRAIL_HOME": str(cwd / "_home"), "PYTHONPATH": str(REPO)})
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "taskrail.cli", *args], cwd=cwd, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


class RouterToolDoesNotGetTheProviderKey(unittest.TestCase):
    def agent(self, root, key_env):
        from taskrail.router import Agent
        (root / "router.json").write_text(json.dumps({
            "tiers": {"cheap": "m"}, "accounts": {"main": {"api_key_env": key_env, "limit": "none", "free": True}},
            "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}}, "spend_log": "s.jsonl"}), encoding="utf-8")
        ns = argparse.Namespace(root=str(root), config=str(root / "router.json"), task="t", tier="cheap", account="main", effort="low",
                                allow=None, log=None, web=False, max_searches=0, max_tokens=None, guarded=False, evidence_refs=False,
                                guard_dir=str(root / "g"), max_turns=5)
        return Agent(ns)

    def test_key_is_not_visible_whatever_the_variable_is_called(self):
        for name in ("ANTHROPIC_API_KEY", "TR_PROVIDER_CRED", "MY_LLM_PASS"):  # the last two do not look like secret names
            with self.subTest(name=name), tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {name: DUMMY}):
                code, out, err = self.agent(pathlib.Path(d), name)._exec(f"printenv {name}", 30)
                self.assertNotIn(DUMMY, out + err)

    def profile(self, text, cmd, **env):
        """What a tool command sees when the user's shell profile sets variables itself."""
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            pathlib.Path(home, ".bash_profile").write_text(text, encoding="utf-8", newline="\n")
            with mock.patch.dict(os.environ, {"HOME": home, "TR_PROVIDER_CRED": DUMMY, **env}):
                return self.agent(pathlib.Path(d), "TR_PROVIDER_CRED")._exec(cmd, 30)

    def test_a_key_set_again_by_the_shell_profile_is_removed_too(self):
        text = "".join(f"export {n}={DUMMY}\n" for n in ("TR_PROVIDER_CRED", "OTHER_API_KEY", "my_token", "TASKRAIL_SEAL_KEY")) + f"PLAIN_SECRET={DUMMY}\nexport TR_PLAIN=visible\nIFS=:\nexport BASH_ENV=~/later\necho export LATER_TOKEN={DUMMY} > ~/later\n"
        code, out, err = self.profile(text, 'printenv; set; echo "<$TR_PROVIDER_CRED$OTHER_API_KEY$PLAIN_SECRET>"; bash -c printenv; w=a:b; echo $w "end $TR_PLAIN"')
        self.assertEqual(code, 0, err)
        self.assertNotIn(DUMMY, out + err); self.assertIn("<>", out); self.assertIn("a b end visible", out)  # its IFS still counts

    def test_a_key_the_profile_makes_read_only_stops_the_command(self):
        code, out, err = self.profile(f"declare -rx TR_PROVIDER_CRED={DUMMY}\n", "echo ran; printenv")
        self.assertEqual(code, 126); self.assertNotIn("ran\n", out); self.assertNotIn(DUMMY, out + err); self.assertIn("read-only", err)

    def test_a_profile_that_breaks_the_removal_stops_the_command(self):
        code, out, err = self.profile(f"readonly __tr_n=x\nexport OTHER_TOKEN={DUMMY}\n", "printenv")
        self.assertEqual(code, 126); self.assertNotIn(DUMMY, out + err)

    def test_an_exempted_name_from_the_profile_stays_but_never_the_provider_key(self):
        code, out, err = self.profile("export TR_READ=profile-was-read\nexport NPM_TOKEN=kept-value\nexport TR_PROVIDER_CRED=" + DUMMY + "\n", "printenv NPM_TOKEN; printenv", TASKRAIL_ENV_KEEP="NPM_TOKEN,TR_PROVIDER_CRED")
        self.assertEqual(code, 0, err); self.assertEqual(out.splitlines()[0], "kept-value"); self.assertIn("TR_READ=profile-was-read\n", out); self.assertNotIn(DUMMY, out + err)

    def test_an_unrelated_variable_is_still_passed(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"TR_PLAIN_SETTING": "visible", "TR_PROVIDER_CRED": DUMMY}):
            code, out, _ = self.agent(pathlib.Path(d), "TR_PROVIDER_CRED")._exec("printenv TR_PLAIN_SETTING", 30)
            self.assertIn("visible", out)

    def test_scrub_names_wins_over_an_exemption(self):
        base = {"TR_PROVIDER_CRED": DUMMY, "OTHER": "1", "TASKRAIL_ENV_KEEP": "TR_PROVIDER_CRED"}
        env = boundary.child_env("tool", base, keep=("TR_PROVIDER_CRED",), scrub_names=("tr_provider_cred",))
        self.assertNotIn("TR_PROVIDER_CRED", env)
        self.assertEqual(env["OTHER"], "1")


class MalformedAttestationRows(unittest.TestCase):
    ROWS = ["[]", "5", '"s"', "null", '{"hmac":"\u00e9"}', '{"level":"L2"}', '{"verdict":"pass"}', '{"verdict":["a"],"level":"L2"}',
            '{"verdict":"pass","level":"L9"}', "{not json", "   "]

    def load(self, row, key):
        with tempfile.TemporaryDirectory() as d:
            st = pathlib.Path(d)
            (st / verify.VERIFICATIONS_DIR).mkdir(parents=True)
            (st / verify.VERIFICATIONS_DIR / "task-1.attestations.jsonl").write_text(row + "\n", encoding="utf-8")
            env = {"TASKRAIL_SEAL_KEY": key} if key else {}
            with mock.patch.dict(os.environ, env):
                if not key:
                    os.environ.pop("TASKRAIL_SEAL_KEY", None)
                return verify.attestations(st, "task-1"), verify.skipped_attestation_rows(st, "task-1")

    def test_no_row_raises_and_none_is_evidence_with_or_without_a_key(self):
        for key in (KEY, None):
            for row in self.ROWS:
                with self.subTest(key=bool(key), row=row):
                    rows, skipped = self.load(row, key)
                    self.assertEqual(rows, [])
                    self.assertEqual(skipped, 0 if not row.strip() else 1)

    def test_a_signed_row_is_still_accepted_among_bad_ones(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": KEY}):
            st = pathlib.Path(d)
            (st / verify.VERIFICATIONS_DIR).mkdir(parents=True)
            good = {"level": "L2", "verdict": "pass", "by": "reviewer", "contract_sha": "c", "artifacts_digest": "a"}
            good["hmac"] = verify._sign({k: good.get(k) for k in ("level", "verdict", "by", "contract_sha", "artifacts_digest", "subject", "claim_sha")})
            lines = ["[]", json.dumps(good), '{"hmac":"\u00e9"}']
            (st / verify.VERIFICATIONS_DIR / "task-1.attestations.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.assertEqual(len(verify.attestations(st, "task-1")), 1)
            self.assertEqual(verify.skipped_attestation_rows(st, "task-1"), 2)

    def test_verify_status_and_approve_do_not_crash_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            sealed = {"TASKRAIL_SEAL_KEY": KEY}
            self.assertEqual(cli(["init"], root, sealed).returncode, 0)
            self.assertEqual(cli(["new", f"--check-command={sys.executable} --version", "--", "demo"], root, sealed).returncode, 0)
            self.assertEqual(cli(["verify"], root, sealed).returncode, 0)
            att = next((root / ".taskrail").rglob("*.attestations.jsonl"), None)
            path = att or next((root / ".taskrail" / "verifications").glob("*.json")).with_suffix(".attestations.jsonl")
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write("[]\n5\n" + '{"hmac":"\u00e9"}' + "\n")
            for args in (["verify"], ["verify", "status"], ["approve"]):
                p = cli(args, root, sealed)
                self.assertNotIn("Traceback", p.stderr, f"{args}: {p.stderr[-400:]}")
                self.assertNotIn("AttributeError", p.stderr + p.stdout)
                self.assertNotIn("TypeError", p.stderr + p.stdout)


class McpAuthoredChecksAndLimits(unittest.TestCase):
    def test_repo_is_confined_to_the_workspace(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(mcp_server, "WORKDIR", d):
            os.makedirs(os.path.join(d, "sub"))
            self.assertEqual(mcp_server.build_cli_args("taskrail_context", {"repo": "sub"}), ["context", "--repo", "sub"])
            self.assertEqual(mcp_server.build_cli_args("taskrail_context", {}), ["context", "--repo", "."])
            for bad in ("..", "../x", str(pathlib.Path(d).parent), os.path.join(d, "..", "other")):
                with self.subTest(repo=bad), self.assertRaises(ValueError):
                    mcp_server.build_cli_args("taskrail_context", {"repo": bad})

    def test_a_hung_tool_call_is_stopped(self):
        with mock.patch("taskrail.shell.run_tree", side_effect=subprocess.TimeoutExpired(["x"], 1)) as m, \
                mock.patch.dict(os.environ, {"TASKRAIL_MCP_TOOL_TIMEOUT": "7"}):
            out = mcp_server.run_tool("taskrail_status", {})
        self.assertTrue(out["isError"])
        self.assertIn("stopped after 7s", out["content"][0]["text"])
        self.assertEqual(m.call_args.kwargs["timeout"], 7.0)

    def test_default_and_invalid_timeouts(self):
        with mock.patch.dict(os.environ, {"TASKRAIL_MCP_TOOL_TIMEOUT": "nope"}):
            self.assertEqual(mcp_server.tool_timeout(), mcp_server.TOOL_TIMEOUT_S)
        with mock.patch.dict(os.environ, {"TASKRAIL_MCP_TOOL_TIMEOUT": "-3"}):
            self.assertEqual(mcp_server.tool_timeout(), mcp_server.TOOL_TIMEOUT_S)

    def test_a_task_created_by_a_launched_client_says_so_and_an_owner_task_does_not(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.assertEqual(cli(["init"], root).returncode, 0)
            self.assertEqual(cli(["new", f"--check-command={sys.executable} --version", "--", "from the client"], root, {"TASKRAIL_CONTEXT": "mcp"}).returncode, 0)
            p = cli(["verify"], root)
            self.assertIn("created from inside a TaskRail mcp context", p.stdout)
            j = cli(["verify", "--json"], root)
            self.assertEqual(json.loads(j.stdout)["checks_authored_in"], "mcp")
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            cli(["init"], root)
            cli(["new", f"--check-command={sys.executable} --version", "--", "mine"], root)
            self.assertNotIn("created from inside", cli(["verify"], root).stdout)


if __name__ == "__main__":
    unittest.main()
