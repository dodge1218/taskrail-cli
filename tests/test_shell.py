import os, pathlib, sys, tempfile, unittest
from unittest import mock

from taskrail import shell


class FindBashTests(unittest.TestCase):
    def test_wsl_launcher_is_never_accepted(self):
        for p in (r"C:\Windows\System32\bash.exe", r"C:\Windows\sysnative\bash.exe", r"C:\Users\x\AppData\Local\Microsoft\WindowsApps\bash.exe"):
            self.assertTrue(shell._is_wsl_launcher(p), p)
        self.assertFalse(shell._is_wsl_launcher(r"C:\Program Files\Git\bin\bash.exe"))

    def test_env_override_wins(self):
        f = pathlib.Path(tempfile.mkdtemp()) / "bash"
        f.write_text("x")
        with mock.patch.dict(os.environ, {"TASKRAIL_BASH": str(f)}):
            self.assertEqual(shell.find_bash(), str(f))

    @unittest.skipUnless(sys.platform == "win32", "windows only")
    def test_windows_result_is_not_the_launcher(self):
        b = shell.find_bash()
        if b:
            self.assertFalse(shell._is_wsl_launcher(b), b)

    @unittest.skipUnless(sys.platform == "win32", "windows only")
    def test_windows_rejects_launcher_found_on_path(self):
        fake = pathlib.Path(tempfile.mkdtemp()) / "System32"
        fake.mkdir()
        (fake / "bash.exe").write_text("x")
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("TASKRAIL_BASH", "PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("shutil.which", side_effect=lambda n: str(fake / "bash.exe") if n == "bash" else None):
            self.assertIsNone(shell.find_bash())  # only the launcher is visible: refuse rather than run it

    def test_router_executor_reports_clearly_when_no_bash(self):
        from taskrail import router
        ag = router.Agent.__new__(router.Agent)
        ag.root = pathlib.Path(tempfile.mkdtemp())
        with mock.patch.object(router, "find_bash", return_value=None):
            rc, out, err = ag._exec("echo hi", 5)
        self.assertEqual(rc, 127)
        self.assertIn("no usable bash", err)

    @unittest.skipUnless(shell.find_bash(), "needs bash")
    def test_executor_really_runs_a_command(self):
        from taskrail import router
        ag = router.Agent.__new__(router.Agent)
        ag.root = pathlib.Path(tempfile.mkdtemp())
        rc, out, err = ag._exec("echo hi", 30)
        self.assertEqual((rc, out.strip()), (0, "hi"), (out, err))


if __name__ == "__main__":
    unittest.main()
