"""Token accounting per execution path: measured, measured zero, unreported and malformed are four different answers, retries add up, and cache reads
and writes are each counted once. No model, no network."""
import argparse, io, json, os, pathlib, subprocess, sys, tempfile, time, unittest, urllib.error
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from taskrail import cli, impact, resources, router, routing, usage_wrap, zen  # noqa: E402

PY = sys.executable.replace("\\", "/")
NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}
CODEX = {"type": "turn.completed", "usage": {"input_tokens": 1000, "cached_input_tokens": 700, "cache_write_input_tokens": 200, "output_tokens": 50}}
CLAUDE = {"type": "result", "usage": {"input_tokens": 100, "cache_read_input_tokens": 700, "cache_creation_input_tokens": 200, "output_tokens": 50}}
OPENCLAW = {"result": {"meta": {"agentMeta": {"usage": {"input": 100, "cacheRead": 700, "cacheWrite": 200, "output": 50, "total": 1050}}}}}
FULL = {"tokens": 1050, "input": 1000, "cached": 700, "cache_write": 200, "output": 50}


def zero(event):
    return json.loads(json.dumps(event), parse_int=lambda _: 0)


def seen(path):
    """How TaskRail reads a run's report; before usagefile existed that was: the file's number, or nothing when there is no file."""
    try:
        from taskrail import usagefile
        return usagefile.read(path)
    except ImportError:
        n = cli.read_usage_report(path)[0] if path.exists() else None
        return {"status": "unreported" if n is None else "measured", "tokens": n}


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.d = pathlib.Path(t.name)
        self.env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT), "TASKRAIL_HOME": str(self.d / "home"), "TASKRAIL_AUTH_DIR": str(self.d / "auth")}
        for k in ("TASKRAIL_USAGE_FILE", "TASKRAIL_MAX_TOKENS", "TASKRAIL_CONTEXT"):
            self.env.pop(k, None)

    def script(self, name, text):
        (self.d / name).write_text(text, encoding="utf-8")
        return f'"{PY}" "{(self.d / name).as_posix()}"'

    def prints(self, name, *events):
        return self.script(name, "print(%r)\n" % "\n".join(e if isinstance(e, str) else json.dumps(e) for e in events))


class TaskRuns(Temp):
    """`taskrail run`, the queue and the MCP server share run_adapter; every worker below is a real process."""

    def tr(self, *a, **k):
        (self.d / "p").mkdir(exist_ok=True)
        return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.d / "p", env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=90, **NOWIN, **k)

    def task(self, *extra):
        self.tr("init")
        self.tr("new", "x", "--check-command", f'"{PY}" -c pass', "--max-minutes", "1", *extra)
        self.tr("context", "--repo", ".")

    def run_worker(self, command):
        return self.tr("run", "--adapter", "shell", "--command", command)

    def status(self):
        return json.loads(self.tr("status", "--json").stdout), self.tr("status").stdout

    def says(self, name, text):
        return self.script(name, f"import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write({text!r})\n")

    def test_a_plain_script_is_not_reported_and_a_declared_zero_is_measured(self):
        for limit in ([], ["--max-tokens", "1000"]):
            with self.subTest(limit=limit):
                self.task(*limit)
                self.assertIn("not reported", self.run_worker(self.script("s.py", "print('done')")).stdout)
                js, text = self.status()
                self.assertEqual((js["usage"]["tokens"], js["usage"]["complete"], js["unreported_runs"], js["last_run"]["usage_status"]), (None, False, 1, "unreported"))
                self.assertIn("worker tokens reported: not reported", text)
                self.task(*limit)
                self.run_worker(self.says("z.py", '{"tokens": 0}'))
                js, text = self.status()
                self.assertEqual((js["usage"]["tokens"], js["usage"]["complete"], js["last_run"]["usage_status"]), (0, True, "measured"))
                self.assertRegex(text, r"worker tokens reported: 0 of .*\(measured\)")

    def test_retries_add_up_and_one_silent_run_makes_the_total_a_lower_bound(self):
        self.task("--max-tokens", "5000")
        for n in (600, 300):
            self.run_worker(self.says("w.py", json.dumps({"tokens": n})))
        self.assertIn("900 of 5000 (measured)", self.status()[1])
        out = self.run_worker(self.script("s.py", "print('repair')")).stdout
        self.assertIn("at least 900 of 5000", out)
        self.run_worker(self.says("w.py", '{"tokens": 0}'))
        js, text = self.status()
        self.assertEqual((js["tokens_used"], js["usage"]["tokens"], js["usage"]["complete"]), (900, 900, False))
        self.assertEqual(js["usage"]["runs"], {"measured": 3, "partial": 0, "unreported": 1, "malformed": 0})
        proof = self.tr("proof", "--check-acceptance")
        self.assertIn("Worker tokens reported: at least 900 of 5000; 1 run(s) reported no usage", proof.stdout)
        self.assertEqual(json.loads((self.d / "p/.taskrail/proof.json").read_text(encoding="utf-8"))["usage"]["complete"], False)
        self.assertIn("worker tokens reported: at least 900", self.tr("review").stdout)

    def test_a_rejected_report_is_visible_and_never_called_a_measurement(self):
        self.task()
        self.run_worker(self.says("w.py", '{"tokens": -5}'))
        js, text = self.status()
        self.assertIn("impossible number", text)
        self.assertEqual((js["usage"]["tokens"], js["usage"]["runs"]["malformed"], js["last_run"]["usage_status"]), (None, 1, "malformed"))
        self.task("--max-tokens", "1000")
        self.run_worker(self.says("w.py", '{"tokens": 100}'))
        self.run_worker(self.says("w.py", '{"tokens": "x"}'))
        js, text = self.status()
        self.assertEqual((js["tokens_used"], js["usage"]["tokens"]), (1000, 100), "the budget is used up, the measurement is not invented")
        self.assertIn("at least 100 of 1000", text)

    def test_reports_written_by_powershell_and_cmd_are_read(self):
        for i, raw in enumerate(('{"tokens": 7}\r\n'.encode("utf-16"), b'\xef\xbb\xbf{"tokens": 7}', b'{"tokens": 7} \r\n')):
            (self.d / f"{i}.json").write_bytes(raw)
            self.assertEqual(cli.read_usage_report(self.d / f"{i}.json"), (7, None))

    def test_two_model_workers_in_one_run_add_up_and_share_the_limit(self):
        self.task("--max-tokens", "2000")
        wrap = f'"{PY}" -m taskrail.usage_wrap --format codex -- ' + self.prints("m.py", CODEX)
        self.run_worker(self.script("loop.py", f"import subprocess\nfor _ in range(3): print(subprocess.run({wrap!r}, shell=True).returncode, flush=True)\n"))
        js, _ = self.status()
        self.assertEqual(js["tokens_used"], 2100)  # 1050 + 1050; the third was not started
        self.assertEqual(js["usage"]["runs"]["measured"], 1)
        self.assertEqual(pathlib.Path(js["last_run"]["stdout_path"]).read_text(encoding="utf-8").split()[-1], "3")

    def test_a_silent_model_worker_next_to_a_reporting_one_makes_a_lower_bound(self):
        self.task()
        a = f'"{PY}" -m taskrail.usage_wrap --format codex -- ' + self.prints("m.py", CODEX)
        b = f'"{PY}" -m taskrail.usage_wrap --format codex -- ' + self.prints("n.py", "no usage here")
        self.run_worker(self.script("both.py", f"import subprocess\nfor c in ({a!r}, {b!r}): subprocess.run(c, shell=True)\n"))
        self.assertIn("at least 1050", self.status()[1])

    def test_use_reported_before_an_interruption_counts_once(self):
        self.task("--max-tokens", "5000")
        self.run_worker(self.says("w.py", '{"tokens": 100}'))
        root = self.d / "p"
        tid = (root / ".taskrail/active-task").read_text(encoding="utf-8").strip()
        f = root / ".taskrail/tasks" / f"{tid}.json"
        if not f.exists():
            f = cli.task_file_path(root, tid)
        t = json.loads(f.read_text(encoding="utf-8"))
        dead = subprocess.Popen([sys.executable, "-c", "pass"], **NOWIN)
        dead.wait()
        t["execution"].update(state="running", current_run_id="run-1", runner_pid=dead.pid, runner_host=__import__("platform").node())
        f.write_text(json.dumps(t), encoding="utf-8")
        run = cli.task_artifact_dir(root, tid) / cli.ARTIFACTS_DIR / "run-1"
        run.mkdir(parents=True)
        (run / "usage.json").write_text('{"tokens": 40}', encoding="utf-8")
        for _ in range(2):
            js, text = self.status()
            self.assertEqual((js["state"], js["tokens_used"]), ("interrupted", 140))
            self.assertEqual(js["usage"]["runs"]["partial"], 1)
            self.assertIn("at least 140 of 5000", text)

    def test_a_worker_that_outlives_its_runner_is_counted_to_the_end_once(self):
        root, run = self.d / "p", "run-1"
        self.task("--max-tokens", "160")
        tid = (root / ".taskrail/active-task").read_text(encoding="utf-8").strip()
        f = cli.task_file_path(root, tid)
        t = json.loads(f.read_text(encoding="utf-8"))
        dead = subprocess.Popen([sys.executable, "-c", "pass"], **NOWIN)
        dead.wait()
        t["execution"].update(state="running", current_run_id=run, runner_pid=dead.pid, runner_host=__import__("platform").node())
        f.write_text(json.dumps(t), encoding="utf-8")
        u = cli.task_artifact_dir(root, tid) / cli.ARTIFACTS_DIR / run / "usage.json"
        u.parent.mkdir(parents=True)
        self.assertEqual(self.status()[0]["state"], "interrupted")  # nothing reported yet
        for n in (100, 150, 150):
            u.write_text(json.dumps({"tokens": n}), encoding="utf-8")
            js = self.status()[0]
            self.assertEqual((js["tokens_used"], js["usage"]["runs"]["partial"], js["usage"]["runs"]["unreported"]), (n, 1, 0))
        self.run_worker(self.says("w.py", '{"tokens": 5}'))
        self.assertEqual(self.status()[0]["tokens_used"], 155)
        u.write_text('{"tokens": 170}', encoding="utf-8")
        self.assertIn("budget exhausted", self.run_worker(self.says("w.py", '{"tokens": 5}')).stdout)

    def test_a_late_report_follows_the_rules_of_every_report(self):
        from taskrail import usagefile

        def run(limit, *texts):
            ex, f = {"budget": {"max_tokens": limit}}, self.d / "late/run-1/usage.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.unlink(missing_ok=True)
            for i, text in enumerate(texts):
                if text:
                    f.write_text(text, encoding="utf-8")
                usagefile.late(ex, self.d / "late") if i else usagefile.interrupted(ex, "run-1", usagefile.read(f, stopped=True))
            s = usagefile.summary(ex)
            return ex.get("tokens_used", 0), s["tokens"], {k: v for k, v in s["runs"].items() if v}
        self.assertEqual(run(1000, None, '{"tokens": -5}', None), (1000, None, {"malformed": 1}))
        self.assertEqual(run(1000, '{"tokens": 100}', '{"tokens": -5}'), (1000, 100, {"malformed": 1}))
        self.assertEqual(run(1000, '{"tokens": -5}', '{"tokens": 150}', None), (1000, 150, {"malformed": 1}))
        self.assertEqual(run(None, '{"tokens": -5}', '{"tokens": 150}', None), (150, 150, {"malformed": 1}))
        self.assertEqual(run(1000, None, '{"tokens": 0}'), (0, None, {"unreported": 1}))  # a cut-off run proves no zero

    def test_runs_of_two_projects_that_started_in_the_same_nanosecond_are_two(self):
        rows = []
        for i, name in enumerate(("one", "two")):
            home = self.d / name
            home.mkdir()
            with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(cli, "current_root", lambda home=home: home), \
                    mock.patch.object(cli.time, "time_ns", lambda: 1798000000000000001), mock.patch("sys.stdout", new=io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()):
                old = os.getcwd()
                os.chdir(home)
                try:
                    for argv in (["init"], ["new", "x", "--check-command", f'"{PY}" -c pass'], ["context", "--repo", "."],
                                 ["run", "--adapter", "shell", "--command", self.says(f"{name}.py", json.dumps({"tokens": 10 + i}))]):
                        with mock.patch.object(sys, "argv", ["taskrail", *argv]):
                            try:
                                cli.main()
                            except SystemExit as ex:
                                self.assertIn(ex.code, (0, None), argv)
                finally:
                    os.chdir(old)
            rows += resources.ingest_receipts({"accounts": {}}, {}, home / ".taskrail", account="x")
        s = resources.Store(self.d / "store")
        s.append_new(rows)
        self.assertEqual(sorted(sum(r["tokens"].values()) for r in resources.reconcile(s.load()[0])[0]), [10, 11])

    def test_a_worker_stopped_at_the_time_limit_is_a_lower_bound(self):
        self.tr("init")
        self.tr("new", "x", "--check-command", f'"{PY}" -c pass', "--max-minutes", "0.05")
        self.tr("context", "--repo", ".")
        for text, want in (('{"tokens": 50}', "at least 50"), ('{"tokens": 0}', "at least 50")):
            self.run_worker(self.script("slow.py", f"import os, time\nwith open(os.environ['TASKRAIL_USAGE_FILE'], 'w') as f: f.write({text!r})\ntime.sleep(60)\n"))
            self.assertIn(want, self.status()[1])
        self.assertEqual(self.status()[0]["usage"]["runs"], {"measured": 0, "partial": 1, "unreported": 1, "malformed": 0})

    def test_a_limit_booked_by_an_older_version_is_not_called_a_measurement(self):
        from taskrail import usagefile
        s = usagefile.summary({"tokens_used": 100, "usage_invalid_runs": 1, "last_run": {"id": "x"}})
        self.assertEqual((s["tokens"], s["complete"], s["text"]), (None, False, "not reported"))

    def test_queue_dispatch_and_mcp_say_the_same(self):
        plain = self.script("s.py", "print('done')")
        self.task("--agent-command", plain)
        self.tr("adapters", "add", "plain", "--command", plain)
        self.tr("policy", "set", "--allow-queue-dispatch")
        self.tr("queue", "plan", "--dry")
        r = self.tr("queue", "dispatch", "--json")
        got = json.loads(r.stdout)
        self.assertEqual((got["return_code"], got.get("usage_status"), got.get("tokens", "absent")), (0, "unreported", None), r.stderr)
        from taskrail import mcp_server
        with mock.patch.object(mcp_server, "WORKDIR", str(self.d / "p")), mock.patch.dict(os.environ, self.env):
            self.assertIn("worker tokens reported: not reported", mcp_server.run_tool("taskrail_status", {})["content"][0]["text"])

    def test_a_hardware_gate_is_told_that_the_recorded_use_is_a_lower_bound(self):
        a = zen.economic_allowance({"execution": {"budget": {"max_tokens": 1000}, "tokens_used": 100, "unreported_runs": 1}})
        self.assertTrue([u for u in a["unknown"] if u.startswith("recorded")], a)


class Wrapper(Temp):
    def wrap(self, fmt, *events, **env):
        u = self.d / "usage.json"
        for x in self.d.glob("usage.json*"):
            x.unlink()
        r = subprocess.run([sys.executable, "-m", "taskrail.usage_wrap", "--format", fmt, "--", sys.executable, str(self.d / "w.py")] if self.prints("w.py", *events) else [],
                           env={**self.env, "TASKRAIL_USAGE_FILE": str(u), **env}, capture_output=True, text=True, encoding="utf-8", timeout=60, **NOWIN)
        self.assertEqual(r.returncode, 0, r.stderr)
        marks = [x for x in self.d.glob("usage.json.open-*")]
        return (json.loads(u.read_text(encoding="utf-8")) if u.exists() else None), bool(marks)

    def test_every_format_measures_zero_and_silence_differently_and_counts_caches_once(self):
        for fmt, event in (("codex", CODEX), ("claude", CLAUDE), ("openclaw", OPENCLAW)):
            with self.subTest(fmt=fmt):
                u, low = self.wrap(fmt, event)
                self.assertEqual(({k: u[k] for k in FULL}, low), (FULL, False))
                u, low = self.wrap(fmt, zero(event))
                self.assertEqual((u["tokens"], low), (0, False))
                self.assertEqual(self.wrap(fmt, "the CLI failed before it called a model"), (None, True))
                text = json.dumps(event)
                for n in ("1000", "100", "700", "200", "50", "1050"):
                    text = text.replace(f" {n},", ' "?",').replace(f" {n}}}", ' "?"}')
                self.assertEqual(self.wrap(fmt, text), (None, True), text)

    def start(self, name, *events, limit=2000, args=(), wait=None):
        out = "\n".join(json.dumps(e) for e in events)
        self.script(name, f"import os, time\nopen({str(self.d / (name + '.up'))!r}, 'w').close()\n"
                    + (f"while not os.path.exists({str(self.d / wait)!r}): time.sleep(0.02)\n" if wait else "") + f"print({out!r})\n")
        return subprocess.Popen([sys.executable, "-m", "taskrail.usage_wrap", "--format", "codex", *args, "--", sys.executable, str(self.d / name)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env={**self.env, "TASKRAIL_USAGE_FILE": str(self.d / "usage.json"), "TASKRAIL_MAX_TOKENS": str(limit)}, **NOWIN)

    def up(self, name):
        end = time.time() + 30
        while not (self.d / (name + ".up")).exists():
            self.assertLess(time.time(), end)
            time.sleep(0.02)

    def test_workers_of_one_run_cannot_each_reserve_the_whole_limit(self):
        a = self.start("a.py", CODEX, wait="go")
        self.up("a.py")
        b = self.start("b.py", CODEX)
        err = b.communicate(timeout=60)[1]
        (self.d / "go").touch()
        a.communicate(timeout=60)
        self.assertEqual((a.returncode, b.returncode, (self.d / "b.py.up").exists()), (0, 3, False), err)
        self.assertEqual(seen(self.d / "usage.json"), {"status": "measured", "tokens": 1050, "problem": None})
        c = self.start("c.py", CODEX)  # what the first one did not use is free again
        c.communicate(timeout=60)
        self.assertTrue((self.d / "c.py.up").exists())

    def test_workers_with_a_share_run_side_by_side(self):
        ps = [self.start(n, CODEX, args=("--max-tokens", "1100"), limit=2200, wait="go") for n in ("a.py", "b.py")]
        for n in ("a.py", "b.py"):
            self.up(n)
        c = self.start("c.py", CODEX, args=("--max-tokens", "1100"), limit=2200)
        c.communicate(timeout=60)
        (self.d / "go").touch()
        for p in ps:
            p.communicate(timeout=60)
        self.assertEqual(([p.returncode for p in ps], c.returncode, seen(self.d / "usage.json")["tokens"]), ([0, 0], 3, 2100))

    def test_a_worker_without_a_count_keeps_its_reservation(self):
        self.start("a.py", "no usage").communicate(timeout=60)
        b = self.start("b.py", CODEX)
        b.communicate(timeout=60)
        self.assertEqual((b.returncode, (self.d / "b.py.up").exists()), (3, False))

    def test_a_wrapped_worker_inside_a_wrapped_worker_uses_the_outer_reservation(self):
        self.prints("in.py", CODEX)
        self.script("a.py", f"import subprocess, sys\nsys.exit(subprocess.run([sys.executable, '-m', 'taskrail.usage_wrap', '--format', 'codex', '--', sys.executable, {str(self.d / 'in.py')!r}], stdout=subprocess.DEVNULL).returncode)\n")
        p = subprocess.run([sys.executable, "-m", "taskrail.usage_wrap", "--format", "codex", "--", sys.executable, str(self.d / "a.py")], capture_output=True, text=True, timeout=60,
                           env={**self.env, "TASKRAIL_USAGE_FILE": str(self.d / "usage.json"), "TASKRAIL_MAX_TOKENS": "2000"}, **NOWIN)
        self.assertEqual((p.returncode, seen(self.d / "usage.json")["tokens"]), (0, 1050), p.stderr)

    def test_nested_workers_live_on_the_outer_reservation_and_are_held_once(self):
        from taskrail import usagefile
        f = self.d / "usage.json"
        with mock.patch.dict(os.environ, self.env, clear=True):
            outer, other = usagefile.Reporter(f), usagefile.Reporter(f)
            self.assertEqual(outer.admit(1000, 100), 100)
            with mock.patch.dict(os.environ, outer.child_holds()):
                inner, second = usagefile.Reporter(f), usagefile.Reporter(f)
                with self.assertRaises(OverflowError):
                    inner.admit(1000, 500)
                self.assertEqual(inner.admit(1000), 100)  # not 1000
                with self.assertRaises(OverflowError):
                    second.admit(1000, 1)
            self.assertEqual(other.admit(1000), 900)  # the inner 100 are not held a second time
            other.done()
            inner.report({"tokens": 70})
            inner.done()
            with mock.patch.dict(os.environ, outer.child_holds()):
                self.assertEqual(second.admit(1000), 30)
                second.done()
            self.assertFalse(outer.over())
            outer.report({"tokens": 40})
            self.assertTrue(outer.over())  # 70 + 40 of 100
            outer.done()
        self.assertEqual(seen(f)["tokens"], 110)

    def test_a_report_counts_once_when_the_reservation_cannot_be_lowered(self):
        from taskrail import usagefile
        f, write = self.d / "usage.json", pathlib.Path.write_text
        r = usagefile.Reporter(f)
        r.admit(1000, 100)

        def fails(p, *a, **k):
            if ".open-" in p.name:
                raise PermissionError(13, "in use")
            return write(p, *a, **k)
        with mock.patch.object(pathlib.Path, "write_text", fails):
            r.report({"tokens": 40})
        with self.assertRaises(OverflowError):  # too much is reserved now, not too little
            usagefile.Reporter(f).admit(1000, 900)
        r.report({"tokens": 60})
        self.assertEqual(seen(f)["tokens"], 60)

    def test_a_worker_that_started_keeps_its_reservation_when_it_cannot_be_supervised(self):
        from taskrail import proctree
        f = self.d / "usage.json"

        def attach(tree, proc):
            tree.proc, tree.pid = proc, proc.pid
            raise OSError("refused")
        with mock.patch.dict(os.environ, {**self.env, "TASKRAIL_USAGE_FILE": str(f), "TASKRAIL_MAX_TOKENS": "1000"}, clear=True), \
                mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO())), mock.patch.object(sys, "stderr", io.TextIOWrapper(io.BytesIO())):
            with self.assertRaises(FileNotFoundError):
                usage_wrap.main(["--format", "codex", "--", str(self.d / "no-such-program")])
            self.assertEqual(list(self.d.glob("usage.json.open-*")), [])  # nothing started, nothing held
            with mock.patch.object(proctree.Tree, "attach", attach), self.assertRaises(OSError):
                usage_wrap.main(["--format", "codex", "--", sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual([m.read_text() for m in self.d.glob("usage.json.open-*")], ["1000"])

    def test_no_worker_starts_when_its_use_cannot_be_recorded(self):
        (self.d / "file").write_text("", encoding="utf-8")
        self.script("a.py", f"import time; time.sleep(1); open({str(self.d / 'ran')!r}, 'w').close()")
        for limit in ({}, {"TASKRAIL_MAX_TOKENS": "100"}):
            p = subprocess.run([sys.executable, "-m", "taskrail.usage_wrap", "--format", "codex", "--", sys.executable, str(self.d / "a.py")], capture_output=True, text=True, timeout=60,
                               env={**self.env, "TASKRAIL_USAGE_FILE": str(self.d / "file" / "usage.json"), **limit}, **NOWIN)
            self.assertNotEqual(p.returncode, 0)
        time.sleep(2)
        self.assertFalse((self.d / "ran").exists(), "the worker ran without its wrapper")

    def test_an_impossible_count_is_never_a_measurement(self):
        event = json.dumps(CODEX)
        for bad in ("NaN", "Infinity", "2000000000000000"):
            u, low = self.wrap("codex", event.replace("1000", bad))
            self.assertEqual((u["tokens"], low), (50, True), bad)
            self.assertIsNone(self.wrap("codex", '{"type": "turn.completed", "usage": {"input_tokens": %s, "output_tokens": 0}}' % bad)[0]["tokens"], bad)
            self.assertEqual(seen(self.d / "usage.json")["status"], "malformed")

    def test_a_partly_readable_record_is_a_lower_bound(self):
        u, low = self.wrap("codex", {"type": "turn.completed", "usage": {"input_tokens": "?", "output_tokens": 5}})
        self.assertEqual((u["tokens"], low), (5, True))
        self.assertEqual(self.wrap("codex", {"type": "turn.completed", "usage": {"output_tokens": 7}})[1], True)
        u, low = self.wrap("codex", {"type": "turn.started"}, CODEX, {"type": "turn.started"}, {"type": "turn.failed", "error": {}})
        self.assertEqual((u["tokens"], low), (1050, True))

    def test_openclaw_total_without_a_split_is_counted(self):
        u, low = self.wrap("openclaw", {"result": {"meta": {"agentMeta": {"usage": {"total": 1050}}}}})
        self.assertEqual((u["tokens"], low), (1050, False))
        u, low = self.wrap("openclaw", {"result": {"meta": {"agentMeta": {"usage": {"total": 100, "cacheRead": 60, "cacheWrite": 10}}}}})
        self.assertEqual((u["tokens"], u["input"], u["cached"], u["cache_write"]), (100, 100, 60, 10))

    def test_an_error_result_with_zeros_does_not_erase_reported_calls(self):
        call = lambda mid, n: {"type": "assistant", "message": {"id": mid, "usage": {"input_tokens": n, "output_tokens": 1}}}
        t = usage_wrap.UsageTracker("claude")
        for i, e in enumerate((call("a", 100), call("b", 50), {**zero(CLAUDE), "is_error": True})):
            t.ingest(json.dumps(e), i)
        self.assertEqual(t.total(), 152)
        self.assertFalse(t.complete())
        t = usage_wrap.UsageTracker("claude")
        for i, e in enumerate((call(None, 100), call(None, 50))):  # calls without an id are different calls
            t.ingest(json.dumps(e), i)
        self.assertEqual(t.total(), 152)


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass


class ApiLane(Temp):
    CFG = {"tiers": {"cheap": "m", "mid": "m"}, "usd_per_1m": {"m": {"in": 1.0, "cached": 0.1, "cache_write": 1.25, "out": 5.0}}, "max_output_tokens_per_call": 100, "default_account": "a",
           "accounts": {"a": {"provider": "openai", "api_key_env": "ACCT_FAKE_KEY", "limit": "none"}, "c": {"provider": "anthropic", "api_key_env": "ACCT_FAKE_KEY", "limit": "none"}}}
    OPENAI = {"input_tokens": 1000, "output_tokens": 50, "input_tokens_details": {"cached_tokens": 700, "cache_write_tokens": 200}}

    def go(self, answers, account="a", *extra, max_tokens=None):
        home = self.d / "home"
        home.mkdir(exist_ok=True)
        (home / "router.json").write_text(json.dumps(self.CFG), encoding="utf-8")
        (self.d / "t.md").write_text("say hi", encoding="utf-8")
        u, sent, answers = self.d / "u.json", [], iter(answers)

        def urlopen(req, timeout=None):
            sent.append(1)
            a = next(answers)
            if isinstance(a, Exception):
                raise a
            body = {"id": "r", "output": [{"type": "message", "content": [{"text": "hi"}]}], "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn"}
            return Reply(json.dumps({**body, **({} if a is None else {"usage": a})}).encode())
        env = {**self.env, "ACCT_FAKE_KEY": "x", "TASKRAIL_USAGE_FILE": str(u), **({"TASKRAIL_MAX_TOKENS": str(max_tokens)} if max_tokens else {})}
        argv = ["r", "--root", str(self.d), "--task", str(self.d / "t.md"), "--account", account, *extra]
        self.err = None
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sys, "argv", argv), mock.patch("urllib.request.urlopen", urlopen), mock.patch("sys.stdout", new=io.TextIOWrapper(io.BytesIO())), mock.patch("sys.stderr", new=io.TextIOWrapper(io.BytesIO())):
            try:
                router._main()
            except Exception as ex:  # noqa: BLE001
                self.err = ex
        ledger = home / "spend.jsonl"
        rows = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines()] if ledger.exists() else []
        return seen(u), rows, len(sent)

    def test_measured_and_zero_on_both_providers(self):
        u, _, _ = self.go([self.OPENAI])
        self.assertEqual((u["status"], u["tokens"]), ("measured", 1050))
        (self.d / "u.json").unlink()
        u, _, _ = self.go([CLAUDE["usage"]], "c")
        self.assertEqual((u["status"], u["tokens"]), ("measured", 1050))
        (self.d / "u.json").unlink()
        u, _, _ = self.go([{"input_tokens": 0, "output_tokens": 0}])
        self.assertEqual((u["status"], u["tokens"]), ("measured", 0))

    def test_an_answer_without_usage_is_unknown_and_keeps_its_reservation(self):
        for bad in (None, {"input_tokens": "?", "output_tokens": 5}, {"input_tokens": 5}, {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": -3}):
            for account in ("a", "c"):
                for f in self.d.glob("u.json*"):
                    f.unlink()
                (self.d / "home/spend.jsonl").unlink(missing_ok=True)
                u, rows, _ = self.go([bad], account)
                self.assertEqual((u["status"], [r["kind"] for r in rows], self.err), ("unreported", ["reservation"], None), (bad, account))

    def test_a_request_that_was_cut_off_is_unknown_and_a_refused_one_is_zero(self):
        self.assertEqual(self.go([TimeoutError()])[0]["status"], "unreported")
        for f in self.d.glob("u.json*"):
            f.unlink()
        u, _, _ = self.go([urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b""))])
        self.assertEqual((u["status"], u["tokens"]), ("measured", 0))  # an error status is not billed

    def test_a_later_success_does_not_hide_a_lost_request(self):
        a = argparse.Namespace(root=str(self.d), config=str(self.d / "home/router.json"), account="a", tier="cheap", effort="low", allow=None, log=None, task="t")
        self.go([self.OPENAI])
        for f in self.d.glob("u.json*"):
            f.unlink()
        with mock.patch.dict(os.environ, {**self.env, "ACCT_FAKE_KEY": "x", "TASKRAIL_USAGE_FILE": str(self.d / "u.json")}, clear=True):
            ag = router.Agent(a)
            with mock.patch.object(ag, "_send_openai", side_effect=[TimeoutError(), ({"id": "r"}, 100, 0, 0, 5, 0)]):
                with self.assertRaises(TimeoutError):
                    ag.call([])
                ag.call([])
        self.assertEqual(seen(self.d / "u.json")["status"], "partial")
        self.assertEqual(seen(self.d / "u.json")["tokens"], 105)

    def agent(self, max_tokens):
        (self.d / "home").mkdir(exist_ok=True)
        (self.d / "home/router.json").write_text(json.dumps(self.CFG), encoding="utf-8")
        p = mock.patch.dict(os.environ, {**self.env, "ACCT_FAKE_KEY": "x", "TASKRAIL_USAGE_FILE": str(self.d / "u.json"), "TASKRAIL_MAX_TOKENS": str(max_tokens)}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        a = argparse.Namespace(root=str(self.d), config=str(self.d / "home/router.json"), account="a", tier="cheap", effort="low", allow=None, log=None, task="t")
        return lambda: router.Agent(a)

    def test_calls_of_two_agents_cannot_pass_the_limit_together(self):
        new = self.agent(150)  # a call reserves 100
        one, two = new(), new()
        answer = ({"id": "r"}, 10, 0, 0, 5, 0)

        def meanwhile(*a):
            with self.assertRaises(OverflowError):
                two.call([])
            return answer
        with mock.patch.object(one, "_send_openai", meanwhile), mock.patch.object(two, "_send_openai", return_value=answer) as sent:
            one.call([])
            self.assertEqual(sent.call_count, 0)
            two.call([])  # 15 used: there is room again
        self.assertEqual(seen(self.d / "u.json"), {"status": "measured", "tokens": 30, "problem": None})
        with mock.patch.object(one, "_send_openai", side_effect=TimeoutError()), self.assertRaises(TimeoutError):
            one.call([])
        with self.assertRaises(OverflowError):  # the lost call keeps its 100
            new().call([])

    def test_a_context_mode_goes_on_after_an_answer_without_usage(self):
        from taskrail import bounded
        ag = self.agent(10**6)()
        args = argparse.Namespace(mode="compact", history_dir=None, stats_file=str(self.d / "s.json"), max_turns=5, compact_at=50)
        ag.msg_shape = True
        reply = {"id": "r", "output": [{"type": "message", "content": [{"type": "output_text", "text": "hi"}]}]}
        with mock.patch.object(ag, "_send_openai", return_value=(reply, None, 0, 0, 0, 0)), mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(bounded.run(ag, args, "say hi"), 0)
        call = json.loads((self.d / "s.json").read_text(encoding="utf-8"))["calls"][-1]
        self.assertTrue(call["unreported"] and call["input"] > 0)

    def test_an_escalation_adds_to_the_first_tier_and_gets_only_what_is_left(self):
        extra = ("--tier", "cheap", "--accept-cmd", "exit 1", "--escalate-tier", "mid")
        u, _, sent = self.go([self.OPENAI, self.OPENAI], "a", *extra)
        self.assertEqual((u["status"], u["tokens"], sent), ("measured", 2100, 2))
        for how in ({"max_tokens": 1100}, {}):
            for f in self.d.glob("u.json*"):
                f.unlink()
            u, _, sent = self.go([self.OPENAI, self.OPENAI], "a", *extra, *([] if how else ["--max-tokens", "1100"]), **how)
            self.assertEqual((u["tokens"], sent), (1050, 1), how)


class CliLane(Temp):
    def lane(self, *events, rc=0, **acct):
        home = self.d / "home"
        home.mkdir(exist_ok=True)
        self.prints("cli.py", *events)
        (self.d / "cli.py").write_text((self.d / "cli.py").read_text(encoding="utf-8") + f"raise SystemExit({rc})\n", encoding="utf-8")
        cfg = {"accounts": {"sub": {"kind": "cli", "cmd": [sys.executable, str(self.d / "cli.py")], "subscription": True, **acct}}}
        log, u = home / "spend.jsonl", self.d / "u.json"
        for f in [log, *self.d.glob("u.json*")]:
            f.unlink(missing_ok=True)
        with mock.patch.dict(os.environ, {**self.env, "TASKRAIL_USAGE_FILE": str(u)}, clear=True), mock.patch("sys.stderr", new=io.StringIO()):
            try:
                routing.run_cli(cfg, "sub", "task", self.d, log, "l", home)
            except subprocess.TimeoutExpired:
                pass
        rows, _ = resources.ingest_ledger({"accounts": {}}, {}, log)
        return seen(u), rows[-1], resources.total(rows), log

    def test_a_codex_lane_reports_to_the_task_and_to_the_ledger(self):
        u, row, tot, _ = self.lane(CODEX, usage_format="codex")
        self.assertEqual((u["status"], u["tokens"]), ("measured", 1050))
        self.assertEqual((row["tokens"], tot["processed"], tot["token_q"]), ({"in": 100, "out": 50, "cr": 700, "cw": 200}, 1050, "observed"))
        u, _, tot, _ = self.lane(zero(CODEX), "x", usage_format="codex")
        self.assertEqual((u["status"], u["tokens"], tot["token_q"]), ("measured", 0, "observed"))

    def test_a_lane_without_a_count_is_not_an_observed_zero(self):
        for kw in ({}, {"usage_format": "codex"}):
            u, row, tot, log = self.lane("all done", **kw)
            self.assertEqual((u["status"], row["q"]["tokens"], tot["token_q"]), ("unreported", "unavailable", "unavailable"))
            self.assertEqual((u["status"], row["q"]["tokens"], tot["token_q"], resources._tokens(tot)), ("unreported", "unavailable", "unavailable", "not reported"))
        mixed = resources.total([row, dict(row, tokens={"in": 5, "out": 0, "cr": 0, "cw": 0}, q={"tokens": "observed"})])
        self.assertEqual((mixed["token_q"], resources._tokens(mixed)), ("estimated", "at least 5 (1 call(s) not reported)"))
        with mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(self.d / "h2"), "HOME": str(self.d / "h2")}):
            impact.ingest_ledger(log)
            s = impact.stats()
        self.assertEqual([x["unreported"] for x in s["usage"].values()], [1])
        self.assertIn("1 call(s) gave no complete count", impact.render_stats(s))

    def test_a_lane_that_fails_or_times_out_is_unreported(self):
        self.assertEqual(self.lane("login failed", rc=1)[0]["status"], "unreported")
        self.prints("cli.py", "x")
        u, row, _, _ = self.lane("import", timeout_s=0)
        self.assertEqual((u["status"], row["q"]["tokens"]), ("unreported", "unavailable"))

    def test_tokens_seen_before_a_time_limit_are_a_lower_bound_for_the_task_too(self):
        from taskrail import shell
        cut = subprocess.TimeoutExpired("x", 1, output=json.dumps(CODEX) + "\n")
        with mock.patch.object(shell, "run_tree", side_effect=cut):
            u, row, _, _ = self.lane(CODEX, usage_format="codex")
        self.assertEqual((u["status"], u["tokens"]), ("partial", 1050))
        self.assertEqual((sum(row["tokens"].values()), row["q"]["tokens"]), (1050, "estimated"))

    def test_an_impossible_count_is_not_observed(self):
        u, row, _, _ = self.lane(json.dumps(CODEX).replace("1000", "NaN"), usage_format="codex")
        self.assertEqual((u["status"], u["tokens"], row["tokens"]["out"], row["q"]["tokens"]), ("partial", 50, 50, "estimated"))
        u, row, _, _ = self.lane(json.dumps(CODEX).replace("1000", "NaN").replace("50", "0"), usage_format="codex")
        self.assertEqual((u["status"], row["q"]["tokens"]), ("malformed", "unavailable"))

    def test_a_lane_that_reports_by_itself_leaves_the_rest_of_the_run_free(self):
        from taskrail import usagefile
        wrapped = self.prints("inner.py", CODEX)
        self.script("hidden.py", f"import subprocess, sys\nsubprocess.run([sys.executable, '-m', 'taskrail.usage_wrap', '--format', 'codex', '--', sys.executable, {str(self.d / 'inner.py')!r}])\n")
        with mock.patch.dict(self.env, {"TASKRAIL_MAX_TOKENS": "5000"}):
            for acct in ({"cmd": [sys.executable, "-m", "taskrail.usage_wrap", "--format", "codex", "--", sys.executable, str(self.d / "inner.py")]},
                         {"cmd": [sys.executable, "-m", "taskrail.usage_wrap", "--format", "codex", "--", sys.executable, str(self.d / "inner.py")], "usage_format": "codex"},  # not counted twice
                         {"cmd": [sys.executable, str(self.d / "hidden.py")], "usage_format": "self"}):
                u, _, _, _ = self.lane(CODEX, **acct)
                self.assertEqual((u["status"], u["tokens"]), ("measured", 1050), wrapped)
                self.assertEqual(usagefile.Reporter(self.d / "u.json").admit(5000), 3950)
            u, _, _, _ = self.lane("says nothing", usage_format="self")  # it promised a report and gave none
            self.assertEqual(u["status"], "unreported")
            self.assertTrue(usagefile.outstanding(self.d / "u.json"))

    def test_a_cli_lane_is_refused_when_other_workers_hold_the_limit(self):
        u = self.d / "u.json"
        for limit, mark, ok in ((1000, "400", True), (1000, "1000", False)):
            with self.subTest(mark=mark):
                def lane(*a, **k):
                    (self.d / "u.json.open-x").write_text(mark, encoding="ascii")
                    return {}
                with mock.patch.object(routing, "clean_env", side_effect=lambda acct: lane() or dict(os.environ)), mock.patch.dict(self.env, {"TASKRAIL_MAX_TOKENS": str(limit)}):
                    if ok:
                        self.assertEqual(self.lane(CODEX, usage_format="codex")[0]["tokens"], 1050)
                    else:
                        with self.assertRaises(OverflowError):
                            self.lane(CODEX, usage_format="codex")
                        self.assertFalse(u.exists())

    def test_a_remote_lane_uses_the_same_accounting(self):
        for out, want in ((json.dumps(CODEX), ("measured", 1050)), ("no count", ("unreported", None))):
            with mock.patch.object(routing, "remote_run", lambda *a, **k: subprocess.CompletedProcess([], 0, out, "")), mock.patch.object(routing, "remote_probe", lambda *a, **k: (0, "")), \
                    mock.patch.object(routing, "host_of", lambda *a: "h"):
                u = self.lane("unused", usage_format="codex", host="h")[0]
            self.assertEqual((u["status"], u["tokens"]), want)


class Receipts(Temp):
    def ingest(self, files):
        for name, text in files.items():
            p = self.d / "r" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
        return resources.ingest_receipts({"accounts": {}}, {}, self.d / "r", account="x")

    def test_a_total_without_a_split_counts_and_zero_is_observed(self):
        rows = self.ingest({"a.json": {"tokens": 500}, "b.json": {"tokens": 0}})
        self.assertEqual([(sum(r["tokens"].values()), r["q"]["tokens"]) for r in rows], [(500, "estimated"), (0, "observed")])

    def test_two_runs_with_equal_numbers_are_two_and_a_mirrored_copy_is_one(self):
        rows = self.ingest({"t/run-1798000000000000001/usage.json": FULL, "t/run-1798000000000000002/usage.json": FULL, "mirror/run-1798000000000000002/usage.json": FULL, "t/run-1798000000000000001/run.json": {"run_id": "run-1", "tokens": 1050}})
        self.assertEqual(len({r["native"] for r in rows}), 2)
        self.assertEqual({sum(r["tokens"].values()) for r in rows}, {1050})
        old = dict(rows[0], native=rows[0]["native"].split(":")[0], eid="old")  # stored by an older version
        s = resources.Store(self.d / "store")
        self.assertEqual(s.append_new(rows)["added"], 2)
        s.append_new([old])
        kept = resources.reconcile(s.load()[0])[0]
        self.assertEqual(sum(sum(r["tokens"].values()) for r in kept), 2100)

    def test_a_run_imported_while_it_grows_counts_with_its_last_state(self):
        s = resources.Store(self.d / "store")
        for n in (10, 25):
            s.append_new(self.ingest({"run-1798000000000000001/usage.json": {"tokens": n, "input": n, "output": 0}}))
        self.assertEqual([sum(r["tokens"].values()) for r in resources.reconcile(s.load()[0])[0]], [25])

    def test_a_total_next_to_a_split_is_counted_in_full(self):
        rows = self.ingest({"a.json": {"tokens": 16, "input": 4, "output": 2}})
        self.assertEqual((sum(rows[0]["tokens"].values()), rows[0]["q"]["tokens"]), (16, "estimated"))

    def test_a_total_that_equals_the_cache_reads_is_not_dropped(self):
        from taskrail import usagefile
        f = self.d / "r/usage.json"
        f.parent.mkdir()
        usagefile.Reporter(f).report({"tokens": 130, "input": 100, "cached": 20, "output": 30, "source": "codex"})
        usagefile.Reporter(f).report({"tokens": 20})
        self.assertEqual([sum(r["tokens"].values()) for r in self.ingest({})], [150])
        old = self.ingest({"old.json": {"tokens": 150, "input": 100, "cached": 40, "output": 10, "source": "codex"}})
        self.assertEqual(sorted(sum(r["tokens"].values()) for r in old), [110, 150])  # 0.2.0 counted the cache reads twice

    def test_a_session_resumed_under_another_account_is_other_usage(self):
        row = lambda source, account, n: resources.usage_row(source=source, native=f"{source}{account}", ts="2026-12-20T00:00:00Z", account=account, model="m", tokens={"in": n}, mechanism="subscription", session="s", family="codex")
        for native, lane, want in (("a", "b", 30), ("a", "a", 10), ("a_prior", "a", 10), ("codex:plus", "b", 10)):
            kept, shadowed, _ = resources.reconcile([row("codex_session", native, 10), row("router_ledger", lane, 20)])
            self.assertEqual((sum(e["tokens"]["in"] for e in kept), len(shadowed)), (want, int(want == 10)), (native, lane))

    def test_a_count_that_arrives_after_the_ledger_was_imported_replaces_the_unknown(self):
        s, log = resources.Store(self.d / "store"), self.d / "spend.jsonl"
        base = {"id": "a1", "account": "v", "model": "cli:x", "ts": "2026-12-20T00:00:00Z", "usd": 0.05, "requests": 1}
        rows = [{**base, "kind": "reservation", "in": 0, "out": 0}, {**base, "kind": "settle", "in": 0, "out": 0, "usage": "unknown"}, {**base, "kind": "correction", "usd": 0.0, "in": 9, "out": 1, "usage": "observed"}]
        for n in (1, 2, 3, 3):
            log.write_text("".join(json.dumps(r) + "\n" for r in rows[:n]), encoding="utf-8")
            s.append_new(resources.ingest_ledger({"accounts": {}}, {}, log)[0])
            kept = resources.reconcile(s.load()[0])[0]
            self.assertEqual((len(kept), sum(r["usd_metered"] for r in kept)), (1, 0.05))
        self.assertEqual((sum(kept[0]["tokens"].values()), kept[0]["q"]["tokens"]), (10, "observed"))

    def test_an_impossible_receipt_is_kept_apart_and_does_not_stop_the_import(self):
        rows = self.ingest({"a.json": {"tokens": "x", "input": "y"}, "b.json": {"tokens": -4, "input": -4}, "c.json": FULL, "d.json": {"tokens": None}})
        self.assertEqual(resources.Store(self.d / "store").append_new(rows), {"added": 1, "duplicate": 0, "invalid": 3})


if __name__ == "__main__":
    unittest.main()
