"""`gate publish` / `gate submit` need declared, unchanged files and a signed approval; `queue dispatch` applies the checks of `run`."""
from __future__ import annotations

import json
import os
import pathlib
import platform
import subprocess
import sys
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
from taskrail import verify  # noqa: E402
from test_trust_boundary import SYNTHETIC_KEY, Workspace  # noqa: E402


class Publication(Workspace):
    def setUp(self):
        super().setUp()
        self.signed = {**self.plain, "TASKRAIL_SEAL_KEY": SYNTHETIC_KEY}

    def put(self, rel, text="x\n"):
        p = self.work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def approved(self, *deliverables, env=None):
        env = env or self.signed
        self.put("hello.txt", "hello\n")
        tid = self.new_task(*[a for d in deliverables for a in ("--deliverable", d)], env=env)
        self.cli("run", "--dry", env=env)
        self.approve(env)
        return tid

    def approve(self, env):
        self.cli("proof", "--check-acceptance", "--strict", env=env)
        return self.cli("approve", "--by", "owner", env=env)

    def refused(self, *why, env=None, args=()):
        for action in ("publish", "submit"):
            gate = self.cli("gate", action, *args, env=env or self.signed, check=False)
            self.assertNotEqual(gate.returncode, 0, gate.stdout)
            self.assertIn(f"Blocked {action}", gate.stderr)
            self.assertNotIn("Traceback", gate.stderr)
            for w in why:
                self.assertIn(w, gate.stderr)

    def test_a_signed_approval_of_declared_files_passes(self):
        self.approved("hello.txt")
        self.assertIn("nothing else: hello.txt", self.cli("gate", "publish", env=self.signed).stdout)
        self.cli("gate", "submit", env=self.signed)
        self.cli("gate", "publish", "--file", "hello.txt", env=self.signed)

    def test_reject_and_revise_withdraw_it_also_when_the_old_record_is_restored(self):
        tid = self.approved("hello.txt")
        path = self.state("verifications", f"{tid}.approval.json")
        old = path.read_text(encoding="utf-8")
        for verb, state in (("reject", "rejected"), ("revise", "revision_requested")):
            self.cli(verb, "--by", "owner", "--note", "no", env=self.signed)
            self.refused(state)
            path.write_text(old, encoding="utf-8")
            self.refused(f"marked {state}")
        self.approve(self.signed)
        self.cli("gate", "publish", env=self.signed)

    def test_undeclared_work_is_refused(self):
        self.approved()
        self.refused("No deliverables are declared")
        self.cli("gate", "merge", env=self.signed)

    def test_a_missing_or_changed_file_is_refused(self):
        self.approved("hello.txt")
        self.put("hello.txt", "other\n")
        self.refused("Changed since it was verified", "hello.txt")
        (self.work / "hello.txt").unlink()
        self.refused("Declared deliverable missing", "hello.txt")

    def test_a_deliverable_missing_at_approval_is_refused_even_if_accepted_unverified(self):
        self.new_task("--deliverable", "never.txt", env=self.signed)
        self.cli("run", "--dry", env=self.signed)
        self.cli("proof", env=self.signed, check=False)
        self.cli("approve", "--by", "owner", "--accept-unverified", "--note", "x", env=self.signed, check=False)
        self.refused()

    def test_excluded_directories_are_covered_when_declared(self):
        dirs = ("node_modules/p", "__pycache__", ".venv/lib", "dist")
        for d in dirs:
            self.put(d + "/a", "1")
        self.approved(*dirs)
        self.cli("gate", "publish", env=self.signed)
        for d in dirs:
            self.put(d + "/new", "1")
            self.refused("a file was added", d)
            (self.work / d / "new").unlink()
            self.put(d + "/a", "2")
            self.refused("Changed since", d)
            self.put(d + "/a", "1")
        self.cli("gate", "publish", env=self.signed)

    def test_every_named_file_must_be_approved(self):
        self.put("dist/sub/a", "1")
        self.put("dist2/a", "1")
        self.put("node_modules/x.js", "1")
        self.approved("dist")
        self.cli("gate", "publish", "--file", "dist/sub/a", "--file", "dist", env=self.signed)
        for bad in ("hello.txt", "node_modules/x.js", "dist2/a", "dist/none", "dist/../hello.txt", ".", "../out", "dist/sub/a:stream"):
            self.refused("Not in the approved set", bad, args=("--file", "dist/sub/a", "--file", bad))
        self.assertNotEqual(self.cli("gate", "merge", "--file", "dist", env=self.signed, check=False).returncode, 0)

    def test_no_key_wrong_key_and_forged_approvals_are_refused(self):
        tid = self.approved("hello.txt")
        self.refused("No signing key is configured here", "TASKRAIL_SEAL_KEY_FILE", env=self.plain)
        self.refused("not signed with the configured signing key", env={**self.plain, "TASKRAIL_SEAL_KEY": "SYNTHETIC-another-key-0003"})
        path = self.state("verifications", f"{tid}.approval.json")
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["approved_by"] = "someone"
        rec["approval_sha"] = verify.sha(verify._abody(rec))
        path.write_text(json.dumps(rec), encoding="utf-8")
        self.refused("not signed with the configured signing key")

    def test_an_approval_made_before_the_key_must_be_made_again(self):
        self.approved("hello.txt", env=self.plain)
        self.refused("the approval itself is unsigned", env=self.plain)
        self.refused("made without the signing key", "`taskrail approve` again")
        self.approve(self.signed)
        self.cli("gate", "publish", env=self.signed)

    def test_an_old_state_without_an_approval_record_is_refused_not_a_crash(self):
        tid = self.approved("hello.txt", env=self.plain)
        self.state("verifications", f"{tid}.approval.json").unlink()
        self.refused("older TaskRail", "No signing key", env=self.plain)
        proof = self.state("task-artifacts", tid, "proof.json")
        data = json.loads(proof.read_text(encoding="utf-8"))
        data["approval"] = None
        proof.write_text(json.dumps(data), encoding="utf-8")
        self.refused("approval is not recorded")

    def test_plain_local_work_needs_neither_key_nor_deliverables(self):
        self.put("hello.txt")
        self.new_task()
        self.cli("run", "--dry")
        out = self.approve(self.plain).stdout
        self.assertIn("no authority to publish", out)
        self.assertIn("local-unsealed", self.cli("gate", "merge").stdout)


class QueueAppliesTheChecksOfRun(Workspace):
    def setUp(self):
        super().setUp()
        self.mark = self.out / "ran.txt"
        cmd = self.script("w.py", f"open({str(self.mark)!r}, 'a').write('ran')\n")
        self.tid = self.new_task("--agent-command", cmd)
        self.cli("adapters", "add", "w", "--command", cmd)
        self.cli("policy", "set", "--allow-queue-dispatch")
        self.path = self.state("tasks", f"{self.tid}.json")

    def edit(self, change):
        task = self.task_json(self.tid)
        change(task)
        self.path.write_text(json.dumps(task), encoding="utf-8")

    def running(self, pid):
        self.edit(lambda t: t["execution"].update(state="running", runner_pid=pid, runner_host=platform.node(), current_run_id="run-x"))

    def refused(self, why):
        before = self.path.read_bytes()
        for args in (("queue", "dispatch"), ("queue", "dispatch", "--dry-run"), ("run", "--adapter", "w")):
            done = self.cli(*args, check=False)
            self.assertNotEqual(done.returncode, 0, args)
            self.assertIn(why, done.stderr, args)
        self.assertFalse(self.mark.exists(), "the worker was started")
        return before

    def test_a_running_task_is_not_started_twice(self):
        self.running(os.getpid())
        before = self.refused("already running")
        self.assertEqual(before, self.path.read_bytes(), "the running task's file was rewritten")

    def test_an_edited_success_definition_is_not_dispatched(self):
        self.edit(lambda t: t.update(acceptance_checks=[]))
        self.refused("task definition changed")

    def test_an_interrupted_task_is_recovered_and_runs(self):
        gone = subprocess.Popen([sys.executable, "-c", ""])
        gone.wait()
        self.running(gone.pid)
        self.cli("queue", "dispatch")
        self.assertEqual(self.mark.read_text(), "ran")
        self.assertIn("run_interrupted", "".join(p.read_text(encoding="utf-8") for p in self.state().glob("*.jsonl")))


if __name__ == "__main__":
    unittest.main()
