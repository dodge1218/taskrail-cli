"""End to end: an interrupted multi-step run is detected, recorded and recoverable. Real processes, real kill, no mocks."""
import json, os, pathlib, subprocess, sys, tempfile, time, unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
# the subprocesses run in a temp directory, so the package must be importable without being installed (CI runs the suite from a plain checkout)
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO_ROOT), os.environ.get("PYTHONPATH")]))}


PY = "\"" + sys.executable.replace("\\", "/") + "\""  # the running interpreter: a bare `python` does not exist on every machine (e.g. Linux hosts with only python3)


def tr(cwd, *args, timeout=60):
    return subprocess.run([sys.executable, "-m", "taskrail.cli", *args], cwd=cwd, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=timeout)


def kill_tree(pid):
    """Stop a process and everything it started, on either platform (used for workers the test deliberately orphans)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        return
    import signal
    for send in (lambda: os.killpg(pid, signal.SIGKILL), lambda: os.kill(pid, signal.SIGKILL)):
        try:
            send()
        except OSError:
            pass


def state(cwd):
    return json.loads(tr(cwd, "status", "--json").stdout)


class InterruptedRunTests(unittest.TestCase):
    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="tr-recover-"))
        (self.d / "a.txt").write_text("x", encoding="utf-8")
        tr(self.d, "init")
        tr(self.d, "new", "multi-step job", "--check-command", f"{PY} -c pass")
        tr(self.d, "context", "--repo", ".")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def start_long_run(self):
        worker = f"{PY} -c \"import time; time.sleep(120)\""
        runner = subprocess.Popen([sys.executable, "-m", "taskrail.cli", "run", "--adapter", "shell", "--command", worker], cwd=self.d, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                task = json.loads(next((self.d / ".taskrail" / "tasks").glob("*.json")).read_text(encoding="utf-8"))
            except PermissionError:  # Windows, while the file is being replaced; an empty or partial file is still an error
                continue
            if task["execution"].get("worker_pid"):
                return runner, task["execution"]
            time.sleep(0.2)
        runner.kill()
        self.fail("run never reached the worker")

    def test_killed_runner_is_detected_recorded_and_the_task_can_be_run_again(self):
        runner, ex = self.start_long_run()
        self.assertEqual(state(self.d)["state"], "running")  # a live runner is left alone
        again = tr(self.d, "run", "--adapter", "shell", "--command", f"{PY} -c pass")
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("already running", again.stderr + again.stdout)  # no second concurrent run on one task
        runner.kill()  # SIGKILL / TerminateProcess: no cleanup code runs
        runner.wait(30)
        st = state(self.d)
        self.assertEqual(st["state"], "interrupted")
        events = (self.d / ".taskrail" / "events.jsonl").read_text(encoding="utf-8")
        self.assertIn("run_interrupted", events)
        task = json.loads(next((self.d / ".taskrail" / "tasks").glob("*.json")).read_text(encoding="utf-8"))
        self.assertIn("runner process is gone", task["execution"]["last_checkpoint"]["latest_action"])
        again = ("run", "--adapter", "shell", "--command", f"{PY} -c \"open('done.txt','w').write('1')\"")
        r = tr(self.d, *again)  # the worker goes on without its runner, and a second one would write next to it
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(str(ex["worker_pid"]), r.stderr)
        self.assertFalse((self.d / "done.txt").exists())
        kill_tree(ex["worker_pid"])  # the pid is the shell wrapper; its child must not outlive the test either
        time.sleep(0.5)
        ok = tr(self.d, *again)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertTrue((self.d / "done.txt").exists())
        self.assertNotEqual(state(self.d)["state"], "running")

    def test_worker_timeout_kills_the_whole_tree_and_returns(self):
        tr(self.d, "new", "bounded job", "--max-minutes", "0.05", "--check-command", f"{PY} -c pass")
        tr(self.d, "context", "--repo", ".")
        worker = f"{PY} -c \"import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(300)']); time.sleep(300)\""
        t = time.time()
        tr(self.d, "run", "--adapter", "shell", "--command", worker, timeout=90)
        self.assertLess(time.time() - t, 40)
        self.assertNotEqual(state(self.d)["state"], "running")


if __name__ == "__main__":
    unittest.main()


class PidAlive(unittest.TestCase):
    def test_pid_alive_matches_reality(self):
        sys.path.insert(0, str(REPO_ROOT))
        from taskrail.cli import pid_alive
        self.assertTrue(pid_alive(os.getpid()))
        self.assertFalse(pid_alive(0))
        self.assertFalse(pid_alive("junk"))
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertTrue(pid_alive(p.pid))
        finally:
            p.kill()
            p.wait()
        self.assertFalse(pid_alive(p.pid))
