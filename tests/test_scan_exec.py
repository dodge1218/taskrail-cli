"""The approved bytes are the bytes that run, and TaskRail's own helpers do not come from PATH."""
import contextlib, io, os, subprocess, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from taskrail import authorization, cli, proctree, shell  # noqa: E402
from tests.test_authorization import Base  # noqa: E402
from tests.test_scan_files import link  # noqa: E402

NT = os.name == "nt"
TASK = {"id": "t", "execution": {"budget": {"max_tokens": 1000, "max_minutes": 1}}}


class ApprovedScript(Base):
    def setUp(self):
        super().setUp()
        (self.p / "w.py").write_text("open('n.txt', 'w').write('good')", encoding="utf-8")
        self.cmd = f'"{sys.executable}" w.py'.replace("\\", "/"); self.grant(commands=[self.cmd])
        p = mock.patch.dict(os.environ, {"TASKRAIL_CONTEXT": "mcp"}); p.start(); self.addCleanup(p.stop)

    def run_with(self, before_start):
        for a in (("init",), ("new", "g", "--check-command", self.check, "--max-tokens", "1000", "--max-minutes", "1"), ("context",)):
            self.assertEqual(self.tr(*a).returncode, 0)
        real = shell.run_tree

        def late(*a, **kw):  # after the last comparison, before the shell opens the script
            before_start()
            return real(*a, **kw)
        old = os.getcwd(); os.chdir(self.p); self.addCleanup(os.chdir, old)
        out = io.StringIO()
        with mock.patch.object(shell, "run_tree", late), mock.patch.object(sys, "argv", ["taskrail", "run", "--adapter", "shell", "--command", self.cmd]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                cli.main()
            except SystemExit as exc:
                out.write(str(exc))
        os.chdir(old)
        f = self.p / "n.txt"
        return f.read_text(encoding="utf-8") if f.exists() else None, out.getvalue()

    @unittest.skipUnless(NT, "Windows holds the file")
    def test_the_script_cannot_be_replaced_between_comparison_and_start(self):
        denied = []

        def swap():
            (self.p / "new.py").write_text("open('n.txt', 'w').write('other')", encoding="utf-8")
            for change in (lambda: os.replace(self.p / "new.py", self.p / "w.py"), lambda: (self.p / "w.py").write_text("open('n.txt', 'w').write('other')"),
                           lambda: (self.p / "w.py").unlink(), lambda: os.rename(self.p, self.d / "moved")):
                try:
                    change()
                except OSError:
                    denied.append(1)
        ran, out = self.run_with(swap)
        self.assertEqual((ran, len(denied)), ("good", 4), out)
        (self.p / "w.py").write_text("free again", encoding="utf-8")

    @unittest.skipIf(NT, "POSIX refuses instead")
    def test_a_script_that_others_can_replace_is_not_started(self):
        for place, mode in ((self.p, 0o777), (self.p / "w.py", 0o666)):
            with self.subTest(place):
                old = place.stat().st_mode; place.chmod(mode)
                ran, out = self.run_with(lambda: None)
                place.chmod(old)
                self.assertIsNone(ran, out); self.assertIn("other users can change", out)

    def test_an_ordinary_approved_script_runs(self):
        ran, out = self.run_with(lambda: None)
        self.assertEqual(ran, "good", out)

    def test_the_hold_covers_the_private_copy_and_checks(self):
        copy = self.d / "copy"; copy.mkdir(); (copy / "w.py").write_text("other", encoding="utf-8")
        files = authorization.load(self.p)["files"][self.cmd]
        with self.assertRaisesRegex(SystemExit, "changed since"):
            authorization.Hold().take(self.p, copy, files)
        hold = authorization.require_check(self.p, self.check)
        self.assertEqual(len(hold.open), 2 if NT else 0); hold.release()
        (self.d / "check.py").write_text("", encoding="utf-8")

    @unittest.skipUnless(NT, "Windows holds the file")
    def test_the_script_of_a_check_cannot_be_replaced_while_the_check_runs(self):
        (self.p / "c.py").write_text("print('good')", encoding="utf-8")
        check = f'"{sys.executable}" c.py'.replace("\\", "/"); self.grant(commands=[self.cmd], checks=[check])
        real, denied = shell.run_check, []

        def late(*a, **kw):  # after the comparison, before the shell opens the script
            try:
                (self.p / "c.py").write_text("print('other')", encoding="utf-8")
            except OSError:
                denied.append(1)
            return real(*a, **kw)
        with mock.patch.object(shell, "run_check", late), mock.patch.object(cli, "mirror_active"):
            r = cli.run_acceptance_command(self.p, {"command": check}, 1, "t")
        self.assertEqual((Path(r["stdout_path"]).read_text(encoding="utf-8").strip(), denied), ("good", [1]))
        (self.p / "c.py").write_text("free again", encoding="utf-8")

    @unittest.skipUnless(NT, "POSIX refuses links that others can change")
    def test_a_script_reached_through_a_junction_in_the_project_is_refused(self):
        for d, text in (("tools", "good"), ("evil", "other")):
            (self.p / d).mkdir(); (self.p / d / "s.py").write_text(f"open('ran.txt', 'w').write('{text}')", encoding="utf-8")
        cmd = f'"{sys.executable}" tools/s.py'.replace("\\", "/")
        self.grant(commands=[cmd], checks=[self.check])
        hold = authorization.Hold(); files = authorization.load(self.p)["files"][cmd]
        hold.take(self.p, self.p, files); self.assertTrue(hold.open); hold.release()  # an ordinary folder is fine
        (self.p / "tools").rename(self.p / "real")
        link(self.p / "real", self.p / "tools")  # same contents, but the way there can be turned while the script is held
        for hold_of in (lambda: authorization.Hold().take(self.p, None, files), lambda: authorization.begin(self.p, TASK, cmd, self.p, authorization.Hold())):
            with self.assertRaisesRegex(SystemExit, "through a link"):
                hold_of()

    @unittest.skipUnless(NT, "Windows only")
    def test_a_project_that_is_itself_reached_through_a_junction_works(self):
        way = self.d / "way"; link(self.p, way)
        files = {str(way / "w.py"): authorization._digest(self.p / "w.py"), str(self.p / "w.py"): authorization._digest(self.p / "w.py")}
        hold = authorization.Hold(); hold.take(way, None, files); self.assertEqual(len(hold.open), 2); hold.release()

    @unittest.skipUnless(NT, "Windows holds the file")
    def test_a_script_somebody_is_writing_to_is_refused(self):
        with open(self.p / "w.py", "a"), self.assertRaisesRegex(SystemExit, "cannot be kept unchanged"):
            authorization.begin(self.p, TASK, self.cmd, self.p, authorization.Hold())

    @unittest.skipIf(NT, "POSIX rights")
    def test_links_and_sticky_folders(self):
        real = self.d / "real"; real.mkdir(); (real / "s").write_text("1"); (real / "s").chmod(0o644); real.chmod(0o755)
        link = self.d / "link"; link.symlink_to("real")
        self.assertIsNone(authorization._others_can_change(link / "s"))
        real.chmod(0o777); self.assertEqual(authorization._others_can_change(link / "s"), str(real))
        real.chmod(0o1777); self.assertIsNone(authorization._others_can_change(link / "s"))


class Helpers(unittest.TestCase):
    @unittest.skipIf(NT, "POSIX only")
    def test_ps_is_not_taken_from_path_and_gets_no_keys(self):
        with tempfile.TemporaryDirectory() as t:
            fake = Path(t) / "ps"; fake.write_text(f"#!/bin/sh\necho x > '{t}/ran'\n"); fake.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": t + os.pathsep + os.environ["PATH"], "SOME_API_KEY": "k"}), \
                    mock.patch.object(proctree.subprocess, "run", side_effect=subprocess.run) as run:
                proctree._ps("-p", str(os.getpid()))
            self.assertFalse((Path(t) / "ran").exists())
            for c in run.call_args_list:
                self.assertTrue(os.path.isabs(c.args[0][0])); self.assertNotIn("SOME_API_KEY", c.kwargs["env"])

    @unittest.skipUnless(NT, "Windows only")
    def test_taskkill_comes_from_the_system_folder_and_gets_no_keys(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(p.kill)
        with mock.patch.dict(os.environ, {"SOME_API_KEY": "k", "SystemRoot": os.environ["SystemRoot"]}), mock.patch.object(subprocess, "run", side_effect=subprocess.run) as run:
            shell.kill_tree(p)
        self.assertIsNotNone(p.poll()); c = run.call_args
        self.assertTrue(os.path.isabs(c.args[0][0])); self.assertNotIn("SOME_API_KEY", c.kwargs["env"])


if __name__ == "__main__":
    unittest.main()
