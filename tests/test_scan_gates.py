"""The task that is decided on is the task that was named, an approval covers what kind of thing each deliverable is, and init changes nothing."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import cli, mcp_server, verify  # noqa: E402

PY = sys.executable.replace("\\", "/")
OWNER_VARS = ("TASKRAIL_SEAL_KEY", "TASKRAIL_SEAL_KEY_FILE", "TASKRAIL_SEAL_DIR", "TASKRAIL_CONTEXT", "TASKRAIL_PROJECT_COPY")


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.d = self.top / "work"
        self.d.mkdir()
        self.env = {**{k: v for k, v in os.environ.items() if k.upper() not in OWNER_VARS}, "PYTHONPATH": str(REPO), "PYTHONIOENCODING": "utf-8",
                    "TASKRAIL_SEAL_KEY": "SYNTHETIC-KEY-0001", "TASKRAIL_SEAL_DIR": str(self.top / "seal"), "TASKRAIL_AUTH_DIR": str(self.top / "auth")}

    def tr(self, *args, ok=True):
        r = subprocess.run([sys.executable, "-m", "taskrail.cli", *args], cwd=self.d, env=self.env, capture_output=True, text=True, encoding="utf-8",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def put(self, name, text):
        p = self.d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def link(self, name, target, folder=False):
        try:
            os.symlink(target, self.d / name, target_is_directory=folder)
        except OSError:
            if os.name == "nt":
                self.skipTest("this account cannot create links")
            raise

    def proven(self, deliverable):
        self.tr("new", f"make {deliverable}", "--check-command", f'"{PY}" -c pass', "--deliverable", deliverable, "--max-minutes", "1")
        tid = (self.d / ".taskrail" / "active-task").read_text().strip()
        self.tr("context", "--repo", ".")
        self.tr("run", "--dry")
        self.tr("proof", "--check-acceptance")
        return tid

    def task_file(self, tid):
        return self.d / ".taskrail" / "tasks" / f"{tid}.json"


class TheNamedTask(Project):
    def test_a_decision_about_one_task_never_lands_on_another(self):
        self.put("a.txt", "a"); self.put("b.txt", "b")
        self.tr("init")
        a, b = self.proven("a.txt"), self.proven("b.txt")
        own = self.task_file(a).read_bytes()
        self.task_file(a).write_bytes(self.task_file(b).read_bytes())
        other = self.task_file(b).read_bytes()
        for command in (("approve", "--task", a, "--by", "o"), ("reject", "--task", a, "--by", "o", "--note", "n"), ("revise", "--task", a, "--by", "o", "--note", "n"),
                        ("verify", "--task", a), ("proof", "--task", a, "--check-acceptance"), ("contract", "freeze", "--task", a), ("gate", "merge", "--task", a)):
            with self.subTest(command[0]):
                r = self.tr(*command, ok=False)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn(f"not {a}", r.stderr)
                self.assertIsNone(verify.load_approval(self.d / ".taskrail", b))
                self.assertIsNone(verify.load_approval(self.d / ".taskrail", a))
                self.assertEqual(self.task_file(b).read_bytes(), other)
        self.assertNotEqual(self.tr("gate", "publish", "--task", b, ok=False).returncode, 0)
        self.task_file(a).write_bytes(own)
        self.tr("approve", "--task", a, "--by", "o")
        self.tr("gate", "publish", "--task", a)

    def test_the_active_task_and_the_older_layout_are_held_to_it_too(self):
        self.put("a.txt", "a"); self.put("b.txt", "b"); self.tr("init")
        a, b = self.proven("a.txt"), self.proven("b.txt")
        self.task_file(b).unlink()
        (self.d / ".taskrail" / "task.json").write_bytes(self.task_file(a).read_bytes())  # the copy an older version kept, of another task
        with self.assertRaises(SystemExit) as e:
            cli.read_task(self.d)
        self.assertIn(f"not {b}", str(e.exception))

    def test_nothing_is_signed_for_a_task_that_was_not_named(self):
        self.put("a.txt", "a")
        task = {"id": "task-b", "goal": "g", "acceptance_checks": [], "deliverables": ["a.txt"]}
        with self.assertRaises(SystemExit):
            verify.record_approval(self.d / "s", self.d, task, {}, "o", "", True, expected_id="task-a")
        self.assertIsNone(verify.load_approval(self.d / "s", "task-b"))


class WhatADeliverableIs(Project):
    def digest(self, name):
        return verify.deliverable_digests(self.d, [name])[name]

    def test_plain_files_and_folders_keep_the_digest_they_always_had(self):
        self.put("one.txt", "1"); self.put("dist/a", "1"); self.put("dist/sub/b", "2"); (self.d / "dist/empty").mkdir()
        s = lambda t: hashlib.sha256(t).digest()  # noqa: E731
        self.assertEqual(self.digest("one.txt"), s(b"1").hex())
        self.assertEqual(self.digest(str(self.d / "one.txt")), s(b"1").hex())
        self.assertEqual(self.digest("dist"), s(b"a" + s(b"1") + b"sub/b" + s(b"2")).hex())

    def swapped(self, declared, name, target, folder=False):
        before = self.digest(declared)
        os.rename(self.d / name, self.d / "moved")
        self.link(name, target, folder)
        after = self.digest(declared)
        self.assertNotEqual(before, after, "a link took the place of the approved entry unnoticed")
        return after

    def test_a_file_replaced_by_a_link_to_the_same_content(self):
        self.put("a.txt", "1")
        first = self.swapped("a.txt", "a.txt", "moved")
        self.put("again", "1"); os.unlink(self.d / "a.txt"); self.link("a.txt", "again")
        self.assertNotIn(self.digest("a.txt"), (None, first))

    def test_a_folder_replaced_by_a_link_to_the_same_content(self):
        self.put("dist/a", "1"); self.swapped("dist", "dist", "moved", True)

    def test_a_folder_above_the_file_replaced_by_a_link(self):
        self.put("dist/a", "1"); self.swapped("dist/a", "dist", "moved", True)

    def test_a_file_inside_a_folder_replaced_by_a_link(self):
        self.put("dist/a", "1"); self.swapped("dist", "dist/a", "../moved")
        before = self.digest("dist"); self.put("moved", "2")
        self.assertNotEqual(before, self.digest("dist"), "the content behind the link changed unnoticed")

    def test_the_next_link_in_a_chain_counts(self):
        self.put("real", "1"); self.put("mid", "1"); (self.d / "dist").mkdir()
        self.link("top", "mid"); self.link("dist/in", "../mid")
        before = self.digest("top"), self.digest("dist")
        os.unlink(self.d / "mid"); self.link("mid", "real")
        self.assertNotEqual(before[0], self.digest("top")); self.assertNotEqual(before[1], self.digest("dist"))

    def test_links_out_of_the_workspace_and_in_circles_are_not_accepted(self):
        (self.top / "outside").write_text("1"); self.put("dist/a", "1"); self.put("ring/a", "1")
        self.link("out", self.top / "outside"); self.link("dist/out", self.top / "outside"); self.link("self", "self"); self.link("ring/self", "self")
        for name in ("out", "dist", "self"):
            self.assertIsNone(self.digest(name), name)
        self.assertNotEqual(self.digest("ring"), hashlib.sha256(b"a" + hashlib.sha256(b"1").digest()).hexdigest())  # no crash, and never the plain folder

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows thing")
    def test_a_folder_replaced_by_a_junction(self):
        self.put("dist/a", "1"); self.put("tree/sub/a", "1")
        before = self.digest("dist"), self.digest("tree")
        import _winapi
        os.rename(self.d / "dist", self.d / "moved"); _winapi.CreateJunction(str(self.d / "moved"), str(self.d / "dist"))
        os.rename(self.d / "tree/sub", self.d / "moved2"); _winapi.CreateJunction(str(self.d / "moved2"), str(self.d / "tree/sub"))
        after = self.digest("dist"), self.digest("tree")
        self.assertNotIn(None, after); self.assertNotEqual(before[0], after[0]); self.assertNotEqual(before[1], after[1])

    @unittest.skipIf(os.name == "nt", "no such files there")
    def test_a_special_file_in_a_folder_is_noticed(self):
        self.put("dist/a", "1"); before = self.digest("dist"); os.mkfifo(self.d / "dist/pipe")
        self.assertNotEqual(before, self.digest("dist"))

    def test_an_approval_does_not_cover_a_link_that_took_the_files_place(self):
        self.link("probe", "nothing")
        self.put("a.txt", "a"); self.tr("init"); self.proven("a.txt"); self.tr("approve", "--by", "o"); self.tr("gate", "publish")
        os.rename(self.d / "a.txt", self.d / "moved"); self.link("a.txt", "moved")
        r = self.tr("gate", "publish", ok=False)
        self.assertNotEqual(r.returncode, 0, r.stdout); self.assertIn("changed since", r.stderr)


class InitChangesNothing(Project):
    def files(self):
        return {str(p.relative_to(self.d)): p.read_bytes() for p in (self.d / ".taskrail").rglob("*") if p.is_file()}

    def test_init_again_keeps_state_policy_and_adapters(self):
        self.assertIn("Initialized TaskRail state", self.tr("init", "--name", "mine").stdout)
        self.tr("policy", "set", "--disallow-shell-adapter", "--dependency-gate", "approved")
        self.put(".taskrail/adapters.json", '{"mine": 1}')
        before = self.files()
        said = self.tr("init", "--name", "other").stdout
        self.assertIn("already initialized", said); self.assertIn("Nothing was changed", said)
        self.assertEqual(self.files(), before)
        with mock.patch.object(mcp_server, "WORKDIR", str(self.d)), mock.patch.dict(os.environ, self.env, clear=True):
            self.assertFalse(mcp_server.run_tool("taskrail_init", {})["isError"])
            self.assertEqual(self.files(), before)
            mcp_server.run_tool("taskrail_do", {"goal": "g", "check_command": [f'"{PY}" -c pass'], "max_tokens": 1000, "max_minutes": 1})
        for name in ("policy.json", "state.json", "adapters.json"):
            self.assertEqual(self.files()[os.path.join(".taskrail", name)], before[os.path.join(".taskrail", name)], name)

    def test_only_what_is_missing_is_created(self):
        self.tr("init", "--name", "mine")
        state = self.d / ".taskrail" / "state.json"
        kept = state.read_bytes(); (self.d / ".taskrail" / cli.POLICY_FILE).unlink()
        self.assertIn(f"Created what was missing: {cli.POLICY_FILE};", self.tr("init").stdout)
        self.assertEqual(state.read_bytes(), kept)
        self.assertEqual(json.loads((self.d / ".taskrail" / cli.POLICY_FILE).read_text()), {"proof": cli.DEFAULT_PROOF_POLICY})


if __name__ == "__main__":
    unittest.main()
