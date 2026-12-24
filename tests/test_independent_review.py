"""Regression tests for the findings of an independent code review of the trust boundary (synthetic data only).

Each test reproduces what the reviewer demonstrated and fails on the code as it was before the fix:
  1. git, run for the `discriminating` profile, was started with the owner's whole environment, and the workspace controls
     the configuration git reads (a clean filter runs a command of the workspace's choosing).
  2. with a seal directory, deleting the frozen contract let an edited task be re-frozen and sealed as if nothing happened.
  3. hostile JSON (very deep nesting, signatures that are not ASCII) crashed verify/approve/gate instead of being rejected.
  4. a launched worker could withdraw an approval (`taskrail reject`).
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
from taskrail import profiles, verify  # noqa: E402
from test_trust_boundary import SYNTHETIC_KEY, Workspace  # noqa: E402


@unittest.skipUnless(shutil.which("git") and shutil.which("sh"), "needs git and sh")
class GitDoesNotReceiveTheSigningKey(unittest.TestCase):
    def test_a_workspace_chosen_git_filter_never_sees_the_key(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            base = pathlib.Path(tmp).resolve()
            ws, leak = base / "ws", base / "leak.txt"
            ws.mkdir()

            def git(*a):
                subprocess.run(["git", *a], cwd=ws, check=True, capture_output=True)

            git("init", "-q"); git("config", "user.email", "t@example.invalid"); git("config", "user.name", "t")
            (ws / "f.txt").write_text("one\n"); git("add", "."); git("commit", "-qm", "base")
            (ws / "f.txt").write_text("two\n")
            (ws / ".gitattributes").write_text("f.txt filter=probe\n")
            git("config", "filter.probe.clean", "sh -c 'env | grep TASKRAIL_SEAL > " + leak.as_posix() + "; cat'")
            with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": SYNTHETIC_KEY, "TASKRAIL_SEAL_DIR": str(base / "seal"), "TASKRAIL_SEAL_KEY_FILE": str(base / "k")}):
                profiles.p_discriminating(str(ws), {"command": "exit 0", "paths": ["f.txt"], "timeout": 30})
            self.assertTrue(leak.exists(), "the probe filter never ran, so this test proved nothing")
            self.assertEqual(leak.read_text().strip(), "", "git handed signing material to a workspace-chosen filter command")

    def test_every_direct_launch_in_the_profile_and_routing_modules_passes_an_environment(self):
        for name in ("profiles.py", "routing.py"):
            text = (REPO / "taskrail" / name).read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), 1):
                if "subprocess.run(" in line and "mklink" not in line:
                    window = "\n".join(text.splitlines()[lineno - 1: lineno + 3])
                    self.assertIn("env=", window, f"{name}:{lineno} launches a process without choosing its environment")


class Flow(Workspace):
    def signed(self) -> dict:
        return {**self.plain, "TASKRAIL_SEAL_KEY": SYNTHETIC_KEY}   # `gate publish` needs a signed approval

    def approved(self, env=None) -> str:
        env = env or self.signed()
        tid = self.new_task("--deliverable", "hello.txt", env=env)
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        self.cli("run", "--dry", env=env)
        self.cli("proof", "--check-acceptance", "--strict", env=env)
        self.cli("approve", "--by", "owner", env=env)
        self.cli("gate", "publish", env=env)
        return tid


class SealedContractCannotBeSilentlyReplaced(Flow):
    def test_deleting_the_contract_does_not_let_an_edited_task_through(self):
        tid = self.new_task(env=self.owner)
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        self.cli("run", "--dry", env=self.owner)
        contracts = self.state("contracts")
        self.assertTrue(any(contracts.rglob("*.json")), "no contract was frozen at `new`")
        shutil.rmtree(contracts)  # the worker removes the frozen definition of success ...
        path = self.state("tasks", f"{tid}.json")
        task = json.loads(path.read_text(encoding="utf-8"))
        weak = self.script("weak.py", "raise SystemExit(0)\n")
        for c in task["acceptance_checks"]:  # ... and weakens a check
            if isinstance(c, dict):
                c["command"] = weak
                c["type"] = "command"
        task["acceptance_checks"] = task["acceptance_checks"] or [{"name": "check_1", "type": "command", "command": weak, "mandatory": True}]
        path.write_text(json.dumps(task), encoding="utf-8")
        done = self.cli("proof", "--check-acceptance", "--strict", env=self.owner, check=False)
        text = done.stdout + done.stderr
        self.assertNotEqual(done.returncode, 0, text)
        self.assertIn("sealed earlier", text)
        self.assertFalse(any(contracts.rglob("*.json")) if contracts.exists() else False, "a new contract was frozen over the sealed one")

    def test_a_task_that_was_never_sealed_still_gets_its_contract_at_first_proof(self):
        self.approved()  # no seal directory configured: contract frozen at `new`, proof and approval work as before
        self.assertTrue(any(self.state("contracts").rglob("*.json")))


class HostileJsonIsRejectedNotFatal(Flow):
    DEEP = "[" * 100000

    def test_deeply_nested_files_are_not_records(self):
        p = self.out / "deep.json"
        p.write_text(self.DEEP, encoding="utf-8")
        self.assertIsNone(verify._read(p))

    def attest_file(self, tid: str, text: str) -> None:
        d = self.state(verify.VERIFICATIONS_DIR)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{tid}.attestations.jsonl").write_text(text, encoding="utf-8")

    def test_deep_attestation_line_is_skipped_and_counted_and_a_good_row_survives(self):
        tid = self.new_task()
        good = {"verdict": "pass", "level": "L2", "by": "reviewer"}
        self.attest_file(tid, self.DEEP + "\n" + json.dumps(good) + "\n")
        rows, skipped = verify._attestation_rows(self.state(), tid)
        self.assertEqual(skipped, 1)
        self.assertEqual(len(rows), 1)

    def test_non_ascii_signature_is_a_mismatch_not_a_type_error(self):
        self.assertFalse(verify._same("\u00e9\u4e2d", "abcdef"))
        self.assertTrue(verify._same("abc", "abc"))
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": SYNTHETIC_KEY}):
            tid = self.new_task()
            self.attest_file(tid, json.dumps({"verdict": "pass", "level": "L2", "by": "x", "hmac": "\u00e9\u4e2d"}) + "\n")
            rows, skipped = verify._attestation_rows(self.state(), tid)
            self.assertEqual((rows, skipped), ([], 1))

    def test_a_deeply_nested_approval_record_blocks_the_gate_instead_of_crashing_it(self):
        self.approved()
        records = [p for p in self.state().rglob("*.json") if "approval_sha" in p.read_text(encoding="utf-8", errors="replace")]
        self.assertTrue(records, "no approval record found to corrupt")
        for p in records:
            p.write_text(self.DEEP, encoding="utf-8")
        gate = self.cli("gate", "publish", env=self.signed(), check=False)
        text = gate.stdout + gate.stderr
        self.assertNotEqual(gate.returncode, 0)
        self.assertNotIn("Traceback", text)
        self.assertNotIn("RecursionError", text)


class RejectIsAHumanDecision(Flow):
    def test_withdrawing_an_approval_is_refused_inside_a_launched_context(self):
        self.approved()
        env = {**self.plain, "TASKRAIL_CONTEXT": "worker"}
        done = self.cli("reject", "--note", "x", env=env, check=False)
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("refus", (done.stdout + done.stderr).lower())
        gate = self.cli("gate", "publish", env=self.signed(), check=False)
        self.assertEqual(gate.returncode, 0, "the approval must still stand after the refused withdrawal: " + gate.stderr)


if __name__ == "__main__":
    unittest.main()
