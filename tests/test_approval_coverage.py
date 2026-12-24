"""What an approval covers: declared deliverables always and in full; a whole workspace except tool directories, but including the parts of
.git that can run a command or redirect a push. Plus two smaller findings of the same review (short signing key, parallel trees on Linux)."""
from __future__ import annotations

import concurrent.futures
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))
from taskrail import shell, verify  # noqa: E402
from test_trust_boundary import Workspace  # noqa: E402


class Digest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.root = pathlib.Path(t.name).resolve() / "ws"
        self.put("src/a.py", "x = 1\n")

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def whole(self):
        d, why = verify.workspace_digest(self.root)
        self.assertIsNone(why)
        return d

    def link(self, link, target):
        try:
            os.symlink(target, self.root / link, target_is_directory=True)
        except OSError:
            self.skipTest("this account cannot create symbolic links")


class GitSurface(Digest):
    def changed_by(self, rel, before, after):
        if before is not None:
            self.put(rel, before)
        a = self.whole()
        self.put(rel, after)
        return a != self.whole()

    def test_hooks_attributes_and_configuration_are_covered(self):
        self.put(".git/HEAD", "ref: refs/heads/main\n")
        self.assertTrue(self.changed_by(".git/hooks/pre-push", None, "#!/bin/sh\n"), "a new hook went unnoticed")
        self.assertTrue(self.changed_by(".git/hooks/pre-push", "one", "two"))
        self.assertTrue(self.changed_by(".git/info/attributes", None, "* filter=x\n"))
        self.assertTrue(self.changed_by(".git/config", "[core]\n\tbare = false\n", "[core]\n\tbare = false\n\thooksPath = x\n"))
        self.assertTrue(self.changed_by(".git/config", '[remote "origin"]\n\turl = a\n', '[remote "origin"]\n\turl = b\n'))
        self.assertTrue(self.changed_by("vendored/.git/hooks/post-checkout", None, "x"), "a nested repository was ignored")

    def test_a_section_after_a_branch_section_is_still_covered(self):
        self.assertTrue(self.changed_by(".git/config", '[branch "m"]\n\tremote = o\n[core]\n\tx = 1\n', '[branch "m"]\n\tremote = o\n[core]\n\tx = 2\n'))
        self.assertTrue(self.changed_by(".git/config", '[branch "m"]\n', '[branch "m"] merge = x\n[core] x = y\n'))
        self.assertTrue(self.changed_by(".git/config", '[branch "m"]\n', '[branch "m"]\n[core] x = y\n'))

    def test_ordinary_git_activity_does_not_stale_an_approval(self):
        origin = '[remote "origin"]\n\turl = a\n'
        self.put(".git/config", "[core]\n\tbare = false\n" + origin)
        for rel in (".git/index", ".git/HEAD", ".git/refs/heads/x", ".git/objects/aa/bb", ".git/logs/HEAD", ".git/hooks/pre-push.sample"):
            self.assertFalse(self.changed_by(rel, None, "new"), rel)
        self.assertFalse(self.changed_by(".git/config", None, '[core]\n\tbare = false\n' + origin + '[branch "topic"]\n\tremote = origin\n\tmerge = refs/heads/topic\n'))

    def test_a_branch_cannot_be_pointed_at_another_repository(self):
        base = '[remote "o"]\n\turl = a\n[branch "m"]\n\tremote = o\n'
        for line in ("pushRemote = ../bad.git", "remote = ../bad.git", "remote = https://example.invalid/x", "mergeOptions = -s x"):
            self.assertTrue(self.changed_by(".git/config", base, base + "\t" + line + "\n"), line)

    def test_lines_git_reads_differently_are_bound_as_they_are(self):
        for start in ("[core]\n\tfoo = x\\\n[branch \"m\"]\n", "[core]\n\tfoo = x\r[branch \"m\"]\n"):
            (self.root / ".git").mkdir(exist_ok=True)
            (self.root / ".git/config").write_bytes(start.encode())
            a = self.whole()
            (self.root / ".git/config").write_bytes(start.encode() + b"\tmerge = x\n")
            self.assertNotEqual(a, self.whole(), repr(start))

    def test_files_the_configuration_names_are_covered(self):
        self.put(".git/config", '[include]\n\tpath = extra\n[core]\n\thooksPath = "node_modules/h" ; c\n\tattributesFile = .venv/attrs\n')
        self.assertTrue(self.changed_by(".git/extra", None, "[core]\n"), "an included file appeared unnoticed")
        self.assertTrue(self.changed_by("node_modules/h/pre-push", None, "x"), "a hook in the configured directory went unnoticed")
        self.assertTrue(self.changed_by(".venv/attrs", None, "* filter=x\n"))
        self.assertFalse(self.changed_by("node_modules/other", None, "x"))

    def test_settings_that_cannot_be_followed_with_certainty_are_refused_not_ignored(self):
        inc = b"[include]\n\tpath = "
        for name, raw in {"comment that seems to continue": b"[include]\n# x \\\n path=evil\n", "byte order mark": b"\xef\xbb\xbf[include] path=evil\n",
                          "very large": inc + b"evil\n" + b"# x\n" * 300_000, "NUL": inc + b"evil\0zz\n", "prefix": inc + b"%(prefix)/evil\n",
                          "optional": b"[core]\n\thooksPath = :(optional)h\n", "device path": b"[core]\n\thooksPath = //?/C:/h\n", "escapes": inc + b'"e\\vil"\n', "open quote": inc + b'"evil\n',
                          "same line": b"[include] path = evil\n", "quoted space": inc + b'" evil"\n', "non-ASCII": inc + "\u00e9".encode() + b"\n",
                          "odd work tree": b"[core]\n\tworktree = \"../w\n\thooksPath = hk\n", "lone CR": inc + b"a\r path=evil\n"}.items():
            (self.root / ".git").mkdir(exist_ok=True)
            (self.root / ".git/config").write_bytes(raw)
            digest, why = verify.workspace_digest(self.root)
            self.assertIsNone(digest, name)
            self.assertIn("Git settings", why, name)
        self.put(".git/config", "[include]\n\tpath = extra\n")
        self.put(".git/extra", "[include]\n\tpath = more\n")
        self.assertIsNone(verify.workspace_digest(self.root)[0], "a nested include was ignored")
        self.put(".git/config", "[core]\n")
        (self.root / ".git/commondir").write_bytes(b" c\n")
        self.assertIsNone(verify.workspace_digest(self.root)[0], "a commondir with a leading space was ignored")

    def test_older_ways_to_name_a_remote_and_a_parent_repository_are_covered(self):
        self.put(".git/config", "[core]\n")
        self.assertTrue(self.changed_by(".git/remotes/origin", None, "URL: x\n"))
        self.assertTrue(self.changed_by(".git/branches/origin", None, "x\n"))
        self.put(".git/modules/HEAD", "decoy")
        self.assertTrue(self.changed_by(".git/modules/s/config", None, "[core]\n"))
        a = verify.workspace_digest(self.root / "src")[0]
        self.put(".git/hooks/pre-push", "x")
        self.assertNotEqual(a, verify.workspace_digest(self.root / "src")[0], "a hook of the repository around the workspace went unnoticed")

    def test_a_file_that_is_a_hook_and_an_included_configuration_is_bound_whole(self):
        for where, conf in ((".git/hooks/pre-commit", "[include]\n\tpath = hooks/pre-commit\n"),
                            ("node_modules/hk/pre-commit", "[core]\n\thooksPath = node_modules/hk\n[include]\n\tpath = ../node_modules/hk/pre-commit\n")):
            self.put(".git/config", conf)
            self.assertTrue(self.changed_by(where, '#!/bin/sh\n[branch "x"]\nx =1\n', '#!/bin/sh\n[branch "x"]\nx =$(echo x)\n'), where)

    def test_a_named_work_tree_never_leads_away_from_the_real_one(self):
        (self.root / "decoy").mkdir()
        hooks = "[core]\n\thooksPath = node_modules/hk\n"
        for extra in ("# worktree = ../decoy\n", "[x]\n\tworktree = ../decoy\n", "\tworktree = ../decoy\n"):
            self.put(".git/config", hooks + extra)
            self.assertTrue(self.changed_by("node_modules/hk/pre-commit", None, "x"), extra)
            os.unlink(self.root / "node_modules/hk/pre-commit")
        self.put(".git/config", hooks)
        self.put(".git/config.worktree", "[core]\n\tworktree = ../decoy\n")
        self.assertTrue(self.changed_by("node_modules/hk/pre-commit", None, "x"))

    def test_a_work_tree_named_in_another_settings_file_is_covered(self):
        main = self.root / "main/.git"
        self.put("main/.git/HEAD", "x")
        self.put("main/.git/config", "[core]\n\thooksPath = node_modules/hk\n")
        self.put("main/.git/worktrees/w/commondir", "../..\n")
        self.put("main/.git/worktrees/w/config.worktree", "[core]\n\tworktree = ../../../../other\n")
        self.put("wt/.git", f"gitdir: {(main / 'worktrees/w').as_posix()}\n")
        self.assertTrue(self.changed_by("other/node_modules/hk/pre-commit", None, "x"))
        self.assertTrue(self.changed_by("wt/node_modules/hk/pre-commit", None, "x"))
        self.put("wt/.git", "x")
        self.put("main/.git/config", "[core]\n\thooksPath = node_modules/hk\n[include]\n\tpath = extra\n")
        self.put("main/.git/extra", "[core]\n\tworktree = ../../other\n")
        self.assertIsNone(verify.workspace_digest(self.root)[0])

    def test_a_second_section_header_on_a_line_is_refused(self):
        for line in ("[core][include]\n path = evil\n", "[core] [include]\n path = evil\n", '[a "b"][include]\n path = evil\n', "[core] x = 1\n[include]\n path = evil\n"):
            self.put(".git/config", line)
            self.assertIsNone(verify.workspace_digest(self.root)[0], line)

    def test_usual_layouts_are_followed(self):
        self.put(".git/config", "[core]\n\thooksPath = .husky/_\n[difftool \"x\"]\n\tpath = C:\\\\Tools\\\\x.exe\n")
        self.put(".git/modules/lib/config", "[core]\n\tworktree = ../../../lib\n\thooksPath = node_modules/h\n")
        self.put("lib/a", "1")
        self.assertTrue(self.changed_by("lib/node_modules/h/pre-push", None, "x"), "the hooks of a submodule went unnoticed")
        if os.name == "nt":
            self.put(".git/config", "[core]\n\thooksPath = " + str(self.root / "node_modules" / "h").replace("\\", "\\\\") + "\n")
            self.assertTrue(self.changed_by("node_modules/h/pre-push", None, "x"))

    def test_a_directory_named_git_does_not_hide_the_repository_around_it(self):
        self.put(".git/config", "[core]\n")
        (self.root / "src/.git").mkdir()
        a = verify.workspace_digest(self.root / "src")[0]
        self.put(".git/config", "[alias]\n\tyy = !x\n")
        self.assertNotEqual(a, verify.workspace_digest(self.root / "src")[0])

    def test_a_path_through_a_link_and_back_is_refused(self):
        self.put("a/b/f", "1")
        self.link("j", self.root / "a/b")
        if os.name != "nt":  # Windows resolves ".." before it looks at links
            self.put(".git/config", "[include]\n\tpath = ../j/../evil\n")
            self.assertIsNone(verify.workspace_digest(self.root)[0])

    def test_hostile_settings_are_judged_quickly(self):
        t0 = time.monotonic()
        for raw in ("[include]\n path = a" + " " * 500_000 + "!\n", "\n" * 900_000, "[include]\n" + "path" * 200_000 + "\n", '[remote "' * 100_000, "[branch \"x\"]\n" + "remote " * 100_000):
            self.put(".git/config", raw)
            verify.workspace_digest(self.root)
        self.assertLess(time.monotonic() - t0, 20)

    def test_many_submodules_are_all_covered(self):
        for i in range(250):
            self.put(f".git/modules/m{i:03}/config", "[core]\n")
        self.assertTrue(self.changed_by(".git/modules/m249/config", None, "[core]\n\tx = 1\n"))

    def test_notes_that_tools_leave_do_not_stale_an_approval(self):
        base = '[remote "o"]\n\turl = a\n[branch "fix]x"]\n\tremote = o\n'
        self.put(".git/config", base)
        for more in ("\tpushRemote = o\n", "\tgk-merge-base = o/m\n\tbase = m\n", '[lfs "https://example.invalid/x"]\n\taccess = basic\n', '[branch "z"]\n\tremote = o\n'):
            self.assertFalse(self.changed_by(".git/config", None, base + more), more)
        self.assertFalse(self.changed_by(".git/config", base, base.replace("url = a\n", "url = a\n\tgh-resolved = base\n")))

    def test_the_repository_behind_commondir_submodules_and_worktrees_is_covered(self):
        self.put(".git/HEAD", "x")
        self.assertTrue(self.changed_by(".git/commondir", None, "../node_modules/g"))
        self.assertTrue(self.changed_by("node_modules/g/hooks/pre-push", None, "x"))
        self.put(".git/modules/libs/a/HEAD", "x")
        self.assertTrue(self.changed_by(".git/modules/libs/a/config", None, "[core]\n"))
        self.assertTrue(self.changed_by(".git/modules/libs/a/hooks/post-checkout", None, "x"))
        outside = self.root.parent / "main" / ".git"
        (outside / "worktrees" / "w" / "hooks").mkdir(parents=True)
        (outside / "hooks").mkdir()
        (outside / "worktrees" / "w" / "commondir").write_text("../..\n")
        self.put("wt/.git", f"gitdir: {(outside / 'worktrees' / 'w').as_posix()}\n")
        a = self.whole()
        (outside / "hooks" / "pre-push").write_text("x")
        self.assertNotEqual(a, self.whole(), "a hook of the main repository went unnoticed in its worktree")

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_git_runs_a_hook_reached_through_an_included_file(self):
        """With real git: ordinary work leaves the digest unchanged, a planted hook runs, and the digest shows it."""
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

        def git(*a):
            return subprocess.run(["git", *a], cwd=self.root, env=env, capture_output=True, text=True, check=True)
        git("init", "-q"); git("add", "src/a.py")
        before = self.whole()
        git("commit", "-q", "-m", "x"); git("branch", "topic")
        self.assertEqual(before, self.whole(), "committing made the approval stale")
        hook = self.root / "node_modules/h/pre-commit"
        self.put("node_modules/h/pre-commit", "#!/bin/sh\necho ran > ran.txt\n")
        hook.chmod(0o755)
        with open(self.root / ".git/extra", "w", newline="\n") as f:
            f.write("[core]\n\thooksPath = node_modules/h\n")
        git("config", "include.path", "extra")
        git("commit", "-q", "--allow-empty", "-m", "y")
        self.assertTrue((self.root / "ran.txt").exists())
        (self.root / "ran.txt").unlink()
        self.assertNotEqual(before, self.whole())


class Deliverables(Digest):
    def test_declared_content_is_covered_inside_every_excluded_directory(self):
        for d in sorted(verify.UNBOUND_DIRS - {".taskrail"}):
            self.put(f"{d}/f.txt", "1")
            self.put(f"dist/{d}/f.txt", "1")
            before = verify.deliverable_digests(self.root, [f"{d}/f.txt", d, "dist"])
            self.assertNotIn(None, before.values())
            self.put(f"{d}/f.txt", "2")
            self.put(f"dist/{d}/f.txt", "2")
            after = verify.deliverable_digests(self.root, [f"{d}/f.txt", d, "dist"])
            self.assertEqual([k for k in before if before[k] == after[k]], [], d)

    def test_a_directory_link_inside_a_deliverable_is_bound_with_its_content(self):
        self.put("one/f", "1"); self.put("two/f", "1"); self.put("dist/a", "1")
        self.link("dist/lib", self.root / "one")
        a = verify.deliverable_digests(self.root, ["dist"])["dist"]
        self.put("one/f", "2")
        b = verify.deliverable_digests(self.root, ["dist"])["dist"]
        self.assertNotEqual(a, b, "the content behind the link changed unnoticed")
        self.put("one/f", "1")
        os.unlink(self.root / "dist/lib")
        self.link("dist/lib", self.root / "two")
        self.assertNotEqual(a, verify.deliverable_digests(self.root, ["dist"])["dist"], "the link was retargeted unnoticed")

    def test_a_link_cycle_ends_and_a_link_out_of_the_workspace_is_not_accepted(self):
        self.put("dist/a", "1")
        self.link("dist/loop", self.root / "dist")
        self.assertIsNotNone(verify.deliverable_digests(self.root, ["dist"])["dist"])
        (self.root.parent / "outside").mkdir()
        self.link("dist/out", self.root.parent / "outside")
        self.assertIsNone(verify.deliverable_digests(self.root, ["dist"])["dist"])


class Approval(Workspace):
    def approve(self, *extra):
        self.new_task(*extra)
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        (self.work / ".git" / "hooks").mkdir(parents=True)
        (self.work / "node_modules" / "m").mkdir(parents=True)
        self.cli("run", "--dry")
        self.cli("proof", "--check-acceptance", "--strict")
        return self.cli("approve", "--by", "owner").stdout

    def test_a_hook_added_after_approval_blocks_the_gate(self):
        out = self.approve()
        self.assertIn("Not covered by this approval", out)
        self.assertIn("node_modules", out)
        self.cli("gate", "merge")
        (self.work / ".git" / "hooks" / "pre-push").write_text("#!/bin/sh\n", encoding="utf-8")
        blocked = self.cli("gate", "merge", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("no longer covers", blocked.stdout + blocked.stderr)

    def test_an_excluded_directory_is_reported_but_does_not_block(self):
        self.approve()  # documented limit: this is what --deliverable is for
        (self.work / "node_modules" / "m" / "i.js").write_text("changed", encoding="utf-8")
        self.cli("gate", "merge")

    def test_a_declared_deliverable_needs_no_warning(self):
        self.assertNotIn("Not covered", self.approve("--deliverable", "hello.txt"))


class SigningKey(unittest.TestCase):
    def test_a_short_key_in_the_environment_is_refused_like_a_short_key_file(self):
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": "x" * 15}):
            with self.assertRaises(SystemExit):
                verify._key()
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": "x" * 16}):
            self.assertEqual(verify._key(), b"x" * 16)


class ParallelTrees(unittest.TestCase):
    def test_a_timeout_in_one_thread_does_not_stop_the_command_of_another(self):
        slow = [sys.executable, "-c", "import time; time.sleep(30)"]
        good = [sys.executable, "-c", "import time; time.sleep(4); print('done')"]
        started = threading.Event()

        def first():
            try:
                return shell.run_tree(slow, timeout=2, reap="timeout", on_start=lambda pid: started.set()).stdout.strip()
            except subprocess.TimeoutExpired:
                return "timeout"

        def second():
            started.wait(20)  # launched while the first command is running, so the first one's stop used to reach it
            return shell.run_tree(good, timeout=30, reap="timeout").stdout.strip()
        with concurrent.futures.ThreadPoolExecutor(2) as ex:
            got = [f.result() for f in (ex.submit(first), ex.submit(second))]
        self.assertEqual(got, ["timeout", "done"])


if __name__ == "__main__":
    unittest.main()
