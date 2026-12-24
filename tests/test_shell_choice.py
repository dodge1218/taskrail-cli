"""Which shell runs a command string TaskRail was given (issue #5 and its Windows-path follow-up)."""
import os, unittest
from unittest import mock

from taskrail import shell


@unittest.skipUnless(os.name == "nt", "Windows shell selection")
class WindowsShellChoice(unittest.TestCase):
    def choose(self, cmd, **env):
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(shell, "find_bash", return_value=r"C:\Git\bin\bash.exe"):
            if "TASKRAIL_SHELL" not in env:
                os.environ.pop("TASKRAIL_SHELL", None)
            return shell.check_shell(cmd)[1]

    def test_posix_style_commands_use_bash(self):
        for c in ("no-such-program-xyz -q", "grep -q ok out.txt && test -f done", "ls /c/Users"):
            self.assertEqual(self.choose(c), "bash", c)

    def test_commands_with_windows_drive_paths_keep_cmd(self):
        for c in (r'C:\Python\python.exe -c "print(1)"', r'"D:\a b\x.exe" --check', r"type C:\logs\out.txt"):
            self.assertEqual(self.choose(c), "cmd.exe", c)

    def test_programs_that_are_cmd_shims_keep_cmd(self):
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "mytool.cmd").write_text("@echo ok", encoding="utf-8")
            with mock.patch.dict(os.environ, {"PATH": d + os.pathsep + os.environ.get("PATH", "")}):
                self.assertEqual(self.choose("mytool --check"), "cmd.exe")
                self.assertEqual(self.choose("git --version"), "bash")  # a real .exe stays on bash

    def test_override(self):
        self.assertEqual(self.choose("python -V", TASKRAIL_SHELL="cmd"), "cmd.exe")
        self.assertEqual(self.choose(r"C:\x.exe", TASKRAIL_SHELL="bash"), "bash")

    def test_no_bash_means_cmd(self):
        with mock.patch.object(shell, "find_bash", return_value=None):
            self.assertEqual(shell.check_shell("python -V")[1], "cmd.exe")


class PosixUnchanged(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "POSIX")
    def test_posix_uses_sh(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TASKRAIL_SHELL", None)
            self.assertEqual(shell.check_shell(r"C:\x.exe")[1], "sh")
