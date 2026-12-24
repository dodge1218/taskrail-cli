"""POSIX systems without Linux's child subreaper and /proc: macOS and the BSDs. The tests take that path on Linux too, with a `ps` that behaves
like the one there. They show what TaskRail does with such a system's answers, not that a real one gives them (scripts/verify-macos.sh does)."""
from __future__ import annotations

import calendar
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from taskrail import proctree, routing
from taskrail.shell import run_tree

ROOT = str(Path(__file__).resolve().parents[1])
# leaves the session, forks again so that its parent is gone, records its pid and keeps the output open
DETACH = ("import os, sys, time\n"
          "print('result', flush=True)\n"
          "if os.fork() == 0:\n"
          "    os.setsid()\n"
          "    if os.fork() == 0:\n"
          "        open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(40)\n"
          "    os._exit(0)\n"
          "while not (os.path.exists(sys.argv[1]) and os.path.getsize(sys.argv[1])): time.sleep(0.05)\n")


@unittest.skipIf(os.name == "nt", "POSIX only")
class OtherPosix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        for name, value in (("LINUX", False), ("_subreaper", False)):
            p = mock.patch.object(proctree, name, value); p.start(); self.addCleanup(p.stop)
        os.environ.pop("TASKRAIL_KEEP_BACKGROUND", None)

    def ps(self, body):
        """Use a `ps` with this shell body, also first on PATH for the remote guard's own shell."""
        (self.d / "ps").write_text(f"#!/bin/sh\nreal={shutil.which('ps')}\n{body}\n", encoding="utf-8"); (self.d / "ps").chmod(0o755)
        p = mock.patch.dict(os.environ, {"PATH": f"{self.d}{os.pathsep}{os.environ['PATH']}"}); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(proctree, "PS", (str(self.d / "ps"),)); p.start(); self.addCleanup(p.stop)

    def stop_later(self, pidfile):
        def stop():
            with contextlib.suppress(OSError, ValueError):
                os.kill(int(pidfile.read_text()), signal.SIGKILL)
        self.addCleanup(stop)

    def left_behind(self):
        beat = self.d / "beat"
        done = run_tree(["/bin/sh", "-c", f"(while :; do echo x >> '{beat}'; sleep 0.1; done) >/dev/null 2>&1 & sleep 0.5; echo done"], timeout=30)
        size = beat.stat().st_size
        time.sleep(1)
        return done, beat.stat().st_size > size

    def test_a_process_left_behind_is_stopped_with_the_ps_of_the_bsds(self):
        # there, "pid=,ppid=" is one column, pid, with the title ",ppid="
        self.ps('for a; do case $a in *=?*) exec "$real" -ax -o pid=;; esac; done; exec "$real" "$@"')
        done, alive = self.left_behind()
        self.assertFalse(alive); self.assertTrue(done.leftover); self.assertTrue(done.leftover_stopped)
        self.assertEqual((done.stdout, done.containment), ("done\n", "process-group"))

    def test_a_process_left_behind_is_stopped_when_ps_is_not_permitted(self):
        self.ps("echo 'ps: Operation not permitted' >&2; exit 1")
        done, alive = self.left_behind()
        self.assertFalse(alive); self.assertTrue(done.leftover); self.assertTrue(done.leftover_stopped)

    def test_the_start_time_does_not_depend_on_the_time_zone(self):
        seen = set()
        for tz in ("UTC", "America/New_York", "Asia/Tokyo"):
            with mock.patch.dict(os.environ, {"TZ": tz}):
                seen.add(proctree.started(os.getpid()))
        self.assertEqual(len(seen), 1, seen); self.assertNotIn(None, seen)

    def test_a_process_counts_as_gone_only_when_that_is_certain(self):
        child = subprocess.Popen(["/bin/sleep", "60"]); self.addCleanup(child.wait); self.addCleanup(child.kill)
        since = proctree.started(child.pid)
        self.assertFalse(proctree.gone(child.pid, since))
        self.assertTrue(proctree.gone(child.pid, "Wed Jan  1 00:00:00 2020"))  # the number belongs to another process
        for since_, answer in ((since, ""), (since, "ps: not permitted"), (since, "12:01"), (None, since), ("other words", since)):
            with self.subTest(since=since_, answer=answer), mock.patch.object(proctree, "_ps", return_value=answer):
                self.assertFalse(proctree.gone(child.pid, since_))
        moved = time.strftime("%a %b %d %H:%M:%S %Y", time.gmtime(calendar.timegm(time.strptime(since, "%a %b %d %H:%M:%S %Y")) + 1))
        with mock.patch.object(proctree, "_ps", side_effect=["S", moved]):  # a BSD derives the time from the clock, which was adjusted
            self.assertFalse(proctree.gone(child.pid, since))
        child.kill()
        end = time.monotonic() + 10
        while not proctree.gone(child.pid, since):  # ended, not collected yet
            self.assertLess(time.monotonic(), end); time.sleep(0.05)
        child.wait()
        with mock.patch.object(proctree, "_ps", return_value=""):  # without ps too
            self.assertTrue(proctree.gone(child.pid, since))

    def test_the_output_is_kept_when_a_process_that_was_not_found_holds_it(self):
        pid = self.d / "pid"; self.stop_later(pid)
        done = run_tree([sys.executable, "-c", DETACH, str(pid)], timeout=35)
        self.assertEqual((done.returncode, done.stdout), (0, "result\n"))
        self.assertTrue(done.leftover); self.assertFalse(done.leftover_stopped)  # reported, and not claimed to be stopped

    def test_the_usage_wrapper_does_not_wait_for_a_process_that_was_not_found(self):
        pid = self.d / "pid"; self.stop_later(pid)
        code = ("import sys\nfrom taskrail import proctree, usage_wrap\nproctree.LINUX = proctree._subreaper = False\n"
                "sys.exit(usage_wrap.main(sys.argv[1:]))\n")
        t0 = time.monotonic()
        done = subprocess.run([sys.executable, "-c", code, "--format", "claude", "--", sys.executable, "-c", DETACH, str(pid)],
                              env={**os.environ, "PYTHONPATH": ROOT}, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=60)
        self.assertLess(time.monotonic() - t0, 25)
        self.assertEqual((done.returncode, done.stdout), (0, "result\n"))

    def test_the_usage_wrapper_ends_while_a_process_that_was_not_found_keeps_writing(self):
        pid, usage = self.d / "pid", self.d / "usage.json"; self.stop_later(pid)
        event = {"type": "assistant", "message": {"id": "m1", "usage": {"input_tokens": 7, "output_tokens": 3}}}
        result = {"type": "result", "usage": {"input_tokens": 7, "output_tokens": 3}}
        writer = DETACH.replace("print('result', flush=True)", f"print({json.dumps(event)!r}); print({json.dumps(result)!r}, flush=True)").replace(
            "time.sleep(40)", "end = time.time() + 40\n        while time.time() < end: os.write(1, b'more\\n'); time.sleep(0.01)")
        code = ("import sys\nfrom taskrail import proctree, usage_wrap\nproctree.LINUX = proctree._subreaper = False\n"
                "sys.exit(usage_wrap.main(sys.argv[1:]))\n")
        t0 = time.monotonic()
        done = subprocess.run([sys.executable, "-c", code, "--format", "claude", "--", sys.executable, "-c", writer, str(pid)],
                              env={**os.environ, "PYTHONPATH": ROOT, "TASKRAIL_USAGE_FILE": str(usage)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
        self.assertLess(time.monotonic() - t0, 25)
        self.assertEqual(done.returncode, 0, done.stderr); self.assertIn("could not be found", done.stderr)
        self.assertEqual(json.loads(usage.read_text())["tokens"], 10)
        self.assertTrue(list(self.d.glob("usage.json.open-*")), "the use must count as incomplete")

    def test_the_usage_wrapper_forwards_everything_to_a_slow_reader(self):
        code = ("import sys\nfrom taskrail import proctree, usage_wrap\nproctree.LINUX = proctree._subreaper = False\n"
                "sys.exit(usage_wrap.main(sys.argv[1:]))\n")
        p = subprocess.Popen([sys.executable, "-c", code, "--format", "claude", "--", sys.executable, "-c", "print(('x' * 99 + chr(10)) * 1250, end='')"],
                             env={**os.environ, "PYTHONPATH": ROOT}, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        time.sleep(8)  # longer than the wrapper waits for leftovers; the worker has ended, and part of its output is still in the pipe
        out, _ = p.communicate(timeout=30)
        self.assertEqual((p.returncode, len(out)), (0, 125000))

    def test_the_remote_guard_stops_attached_children_without_proc(self):
        # no such file arguments exist on a host without /proc
        (self.d / "grep").write_text(f"#!/bin/sh\nfor a; do case $a in /proc/*) exit 2;; esac; done\nexec {shutil.which('grep')} \"$@\"\n", encoding="utf-8")
        (self.d / "grep").chmod(0o755); self.ps('exec "$real" "$@"')
        ssh = mock.patch.object(routing, "ssh_argv", lambda host, line: ["/bin/sh", "-c", line]); ssh.start(); self.addCleanup(ssh.stop)
        for name, cmd in (("after a time limit", '"$@" & wait'), ("after a normal end", '"$@" >/dev/null 2>&1 & sleep 1'),
                          ("deaf to the first signal", 'trap "" TERM; "$@"')):
            with self.subTest(name):
                beat = self.d / name.replace(" ", "-")
                loop = ["/bin/sh", "-c", f"while :; do echo x >> '{beat}'; sleep 0.2; done"]
                with contextlib.suppress(subprocess.TimeoutExpired):
                    routing.remote_run("box1", {"cmd": ["/bin/sh", "-c", cmd, "x", *loop]}, "t", 3)
                size = beat.stat().st_size; time.sleep(1.5)
                self.assertEqual(beat.stat().st_size, size, name)


if __name__ == "__main__":
    unittest.main()
