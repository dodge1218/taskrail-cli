"""Stopping a run (Ctrl-C, SIGTERM) also stops what it started; a hardware queue's turn starts nothing for a run that is gone."""
import json, os, shutil, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import authorization, proctree, shell  # noqa: E402
from taskrail.cli import pid_alive  # noqa: E402

SLOW = "import os, pathlib, time; pathlib.Path('pid').write_text(str(os.getpid())); time.sleep(60)"


class Interrupted(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.p = Path(t.name).resolve()
        (self.p / "slow.py").write_text(SLOW, encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        self.env.update(PYTHONPATH=str(REPO), TASKRAIL_ZEN="off", GIT_CEILING_DIRECTORIES=str(self.p.parent))

    def worker(self):
        end = time.time() + 20
        while time.time() < end:
            try:
                return int((self.p / "pid").read_text())
            except (OSError, ValueError):
                time.sleep(0.05)
        self.fail("the worker did not start")

    def assert_gone(self, pid):
        end = time.time() + 10
        while pid_alive(pid) and time.time() < end:
            time.sleep(0.05)
        self.assertFalse(pid_alive(pid), "the worker outlived the stopped run")

    def test_an_interrupt_inside_run_tree_stops_the_tree(self):
        for exc in (KeyboardInterrupt, SystemExit):
            with self.subTest(exc=exc.__name__):
                (self.p / "pid").unlink(missing_ok=True)
                real, seen = subprocess.Popen.communicate, []
                def communicate(proc, *a, **k):
                    if not seen:
                        seen.append(self.worker()); raise exc()
                    return real(proc, *a, **k)
                with mock.patch.object(subprocess.Popen, "communicate", communicate), self.assertRaises(exc):
                    shell.run_tree([sys.executable, "slow.py"], cwd=self.p, timeout=60)
                self.assert_gone(seen[0])

    def test_the_folder_of_an_interrupted_run_is_free_when_the_call_returns(self):
        def interrupted(proc, *a, **k):
            end = time.time() + 20
            while time.time() < end and not (d / "up").exists():
                time.sleep(0.02)
            raise KeyboardInterrupt
        for i in range(12):
            d = self.p / f"d{i}"
            d.mkdir()
            with mock.patch.object(subprocess.Popen, "communicate", interrupted), self.assertRaises(KeyboardInterrupt):
                shell.run_tree([sys.executable, "-c", "import time; open('up', 'w'); time.sleep(60)"], cwd=d, timeout=60)
            shutil.rmtree(d)   # at once: on Windows this fails while a stopped process still has its folder

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_a_terminated_run_stops_its_worker(self):
        def tr(*a):
            return [sys.executable, "-m", "taskrail.cli", *a]
        for a in (("init",), ("new", "g", "--check-command", "true", "--max-minutes", "1"), ("context",)):
            subprocess.run(tr(*a), cwd=self.p, env=self.env, check=True, capture_output=True, timeout=60)
        r = subprocess.Popen(tr("run", "--adapter", "shell", "--command", f'"{sys.executable}" slow.py'), cwd=self.p, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pid = self.worker()
        r.send_signal(signal.SIGTERM)
        self.assertNotEqual(r.wait(timeout=20), 0)
        self.assert_gone(pid)

    def test_the_gate_starts_nothing_for_a_run_that_is_gone(self):
        dead = subprocess.Popen([sys.executable, "-c", ""]); dead.wait()
        cmd = f'"{sys.executable}" -c "open(\'ran\', \'w\')"'.replace("\\", "/")
        for runner, ran in ((dead.pid, False), (os.getpid(), True)):
            with mock.patch.object(authorization.os, "getpid", return_value=runner):
                argv = authorization.launch_argv({"execution": {"budget": {}}}, cmd, agent=False)
            (self.p / "ran").unlink(missing_ok=True)
            r = subprocess.run(argv, cwd=self.p, env=self.env, capture_output=True, text=True, timeout=30)
            self.assertEqual((r.returncode == 0, (self.p / "ran").exists()), (ran, ran), r.stderr)

    def test_a_reused_process_number_is_not_the_run(self):
        argv = authorization.launch_argv({"execution": {"budget": {}}}, "echo ran", agent=False)
        p = json.loads(argv[-1])
        self.assertEqual(p["started"], proctree.started(os.getpid()))
        self.assertTrue(p["started"])
        p["started"] = "another process"
        r = subprocess.run([*argv[:-1], json.dumps(p)], cwd=self.p, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("ran", r.stdout)

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_sigterm_handling_is_restored(self):
        shell.run_tree([sys.executable, "-c", ""], cwd=self.p, timeout=30)
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)


if __name__ == "__main__":
    unittest.main()
