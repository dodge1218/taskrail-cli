"""Tasks of one project that run at the same time cannot overwrite each other's files, mix their evidence or be credited with another's work."""
import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
FLAGS = {"creationflags": 0x08000000} if os.name == "nt" else {}
PY = f'"{sys.executable}"'
# waits for `go`, writes its file and then any other NAME=TEXT it was given; its marks go to the real project, also from a private copy
WORK = """import os, pathlib, sys, time
name, text, wait = sys.argv[1:4]
p, marks = pathlib.Path(name), pathlib.Path(os.environ['TEST_MARKS'])
(marks / ('began-' + p.stem)).write_text(os.getcwd())
end = time.time() + float(wait)
while time.time() < end and not (marks / 'go').exists():
    time.sleep(0.02)
if text != '-':
    p.write_text(text)
for more in sys.argv[4:]:
    pathlib.Path(more.split('=')[0]).write_text(more.split('=')[1])
print(name, text)
(marks / ('ended-' + p.stem)).write_text(str(time.time()))
"""


class Parallel(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(t.cleanup); self.d = Path(t.name).resolve()
        (self.d / "work.py").write_text(WORK, encoding="utf-8")
        (self.d / "check.py").write_text("import pathlib, sys\nsys.exit(pathlib.Path(sys.argv[1]).read_text() != sys.argv[2])\n", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        self.env.update(PYTHONPATH=str(REPO), TASKRAIL_ZEN="off", GIT_CEILING_DIRECTORIES=str(self.d.parent), TASKRAIL_HOME=str(self.d / ".taskrail" / "home"), TASKRAIL_AUTH_DIR=str(self.d / ".taskrail" / "auth"), TEST_MARKS=str(self.d / ".taskrail"))
        self.procs = []
        self.tr("init")

    def tearDown(self):
        (self.d / ".taskrail" / "go").write_text("")
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            if not p.stdout.closed:
                p.communicate()

    def argv(self, *a):
        return [sys.executable, "-m", "taskrail.cli", *a]

    def tr(self, *a, ok=True):
        r = subprocess.run(self.argv(*a), cwd=self.d, env=self.env, capture_output=True, text=True, timeout=90, **FLAGS)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def new(self, name, text="mine", *extra, declare=True):
        out = self.tr("new", f"write {name}", "--check-command", f"{PY} check.py {name} {text}", *(["--deliverable", name] if declare else []), *extra).stdout
        self.tr("context")
        return out.split("Active task: ")[1].split()[0]

    def use(self, task):
        self.tr("tasks", "use", task)

    def cmd(self, name, text="mine", wait=0, *more):
        return ("run", "--adapter", "shell", "--command", " ".join([f"{PY} work.py {name} {text} {wait}", *more]))

    def start(self, name, text="mine", wait=60, *more):
        p = subprocess.Popen(self.argv(*self.cmd(name, text, wait, *more)), cwd=self.d, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **FLAGS)
        self.procs.append(p)
        self.wait_for(f"began-{Path(name).stem}", p)
        return p

    def wait_for(self, mark, p):
        end = time.time() + 30
        while not (self.d / ".taskrail" / mark).exists():
            self.assertLess(time.time(), end, "the worker did not start")
            self.assertIsNone(p.poll(), "the run ended early")
            time.sleep(0.02)

    def finish(self, *procs):
        (self.d / ".taskrail" / "go").write_text("")
        outs = [p.communicate(timeout=60)[0] for p in procs]
        (self.d / ".taskrail" / "go").unlink()
        return outs

    def proof(self, task):
        self.use(task)
        self.tr("proof", "--check-acceptance", ok=False)
        return json.loads((self.d / ".taskrail" / "verifications" / f"{task}.json").read_text())

    # ---- both write one file
    def test_a_second_worker_cannot_overwrite_the_file_of_a_running_one(self):
        self.new("a.txt")
        p = self.start("a.txt")
        self.new("A.txt" if os.name == "nt" else "a.txt", "other")
        r = self.tr(*self.cmd("a.txt", "other"), ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("a.txt", r.stderr)
        self.assertFalse((self.d / "a.txt").exists())
        self.finish(p)
        self.assertEqual((self.d / "a.txt").read_text(), "mine")
        self.tr(*self.cmd("a.txt", "other"))  # after it ended there is nothing in the way

    def test_a_folder_and_a_file_in_it_are_one_write_set_and_undeclared_means_everything(self):
        (self.d / "out").mkdir()
        self.new("out/a.txt", "mine", "--deliverable", "out")
        p = self.start("out/a.txt")
        self.new("out/b.txt")
        self.assertIn("Refused", self.tr(*self.cmd("out/b.txt"), ok=False).stderr)
        self.new("c.txt", declare=False)
        self.assertIn("--deliverable", self.tr(*self.cmd("c.txt"), ok=False).stderr)
        self.finish(p)
        self.assertFalse((self.d / "out/b.txt").exists() or (self.d / "c.txt").exists())

    # ---- safe work stays parallel
    def test_disjoint_tasks_really_run_at_the_same_time(self):
        a, pa = self.new("a.txt"), self.start("a.txt")
        b, pb = self.new("b.txt"), self.start("b.txt")
        self.assertFalse(list((self.d / ".taskrail").glob("ended-*")))
        self.finish(pa, pb)
        self.assertEqual([self.proof(x)["reasons"] for x in (a, b)], [[], []])

    # ---- evidence
    def test_a_run_that_ends_does_not_take_the_place_of_the_task_selected_meanwhile(self):
        self.new("a.txt")
        p = self.start("a.txt")
        b = self.new("b.txt")
        self.tr(*self.cmd("b.txt"))
        self.finish(p)
        self.tr("proof", "--check-acceptance", "--strict")  # the terminal of task b
        proof = json.loads((self.d / ".taskrail" / "proof.json").read_text())
        self.assertEqual(proof["task_id"], b)
        self.assertIn("b.txt", proof["artifacts"]["last_run"]["command"])

    def test_a_task_can_be_named_when_another_one_is_active(self):
        a = self.new("a.txt")
        p = self.start("a.txt")
        b = self.new("b.txt")
        self.assertIn(f"proof --task {a}", self.finish(p)[0])
        self.tr("proof", "--task", a, "--check-acceptance", "--strict")
        self.assertFalse((self.d / ".taskrail" / "proof.json").exists())  # that copy belongs to the active task
        self.assertEqual((self.d / ".taskrail" / "active-task").read_text().strip() if (self.d / ".taskrail" / "active-task").exists() else b, b)

    # ---- credit
    def test_work_of_another_task_is_not_credited(self):
        a = self.new("a.txt")
        self.tr(*self.cmd("a.txt", "-"))  # a's worker does nothing
        b = self.new("b.txt")
        self.tr(*self.cmd("a.txt"))  # b's worker writes a's file
        rec = self.proof(a)
        self.assertEqual(rec["status"], "inconclusive")
        self.assertIn(b, " ".join(rec["reasons"]))
        self.assertEqual(json.loads(self.tr("verify", "status", "--json", ok=False).stdout)["status"], "inconclusive")  # also when read again later
        self.tr(*self.cmd("a.txt"))
        self.assertEqual(self.proof(a)["status"], "verified")  # its own run makes it its own work

    def test_files_changed_by_a_worker_that_is_still_running_are_not_credited(self):
        a = self.new("a.txt")
        self.tr(*self.cmd("a.txt", "-"))
        self.new("b.txt")
        p = self.start("b.txt")
        (self.d / "a.txt").write_text("mine")
        self.assertEqual(self.proof(a)["status"], "inconclusive")
        self.finish(p)

    def test_a_person_may_edit_between_run_and_proof(self):
        a = self.new("a.txt")
        self.tr(*self.cmd("a.txt", "wrong"))
        (self.d / "a.txt").write_text("mine")
        self.new("b.txt")
        self.tr(*self.cmd("b.txt"))
        self.assertEqual(self.proof(a)["status"], "verified")

    def test_a_check_while_the_tasks_own_worker_runs_proves_nothing(self):
        a = self.new("a.txt")
        (self.d / "a.txt").write_text("mine")
        p = self.start("a.txt", "later")
        for command in (("proof", "--check-acceptance"), ("verify",)):
            self.assertIn("already running", self.tr(*command, ok=False).stderr)
        self.assertEqual(self.task(a)["execution"]["state"], "running")  # and the run's record is untouched
        self.finish(p)
        self.assertEqual(self.proof(a)["status"], "failed")

    def test_a_start_prepared_before_another_run_ended_is_refused_and_keeps_its_result(self):
        from unittest import mock
        from taskrail import cli
        a = self.new("a.txt")
        old = json.loads((self.d / ".taskrail" / "tasks" / f"{a}.json").read_text())
        self.tr(*self.cmd("a.txt"))
        done = json.loads((self.d / ".taskrail" / "tasks" / f"{a}.json").read_text())["execution"]["last_run"]["id"]
        task, context = cli.prepare_dispatch(self.d, old, activate=True)
        with mock.patch.dict(os.environ, self.env, clear=True), self.assertRaises(SystemExit) as e:
            cli.run_adapter(self.d, task, context, "shell", self.cmd("a.txt", "second")[-1])
        self.assertIn("a moment ago", str(e.exception))
        self.assertEqual(json.loads((self.d / ".taskrail" / "tasks" / f"{a}.json").read_text())["execution"]["last_run"]["id"], done)
        self.assertEqual((self.d / "a.txt").read_text(), "mine")

    def task(self, task):
        return json.loads((self.d / ".taskrail" / "tasks" / f"{task}.json").read_text())

    def test_a_slow_proof_cannot_bring_back_an_older_run_and_its_token_count(self):
        (self.d / "spend.py").write_text("import json, os\njson.dump({'tokens': 5}, open(os.environ['TASKRAIL_USAGE_FILE'], 'w'))\nprint('done')\n")
        spend = ("run", "--adapter", "shell", "--command", f"{PY} spend.py")
        (self.d / "slow.py").write_text("import pathlib, time\npathlib.Path('.taskrail/began-slow').write_text('')\nend = time.time() + 60\n"
                                        "while time.time() < end and not pathlib.Path('.taskrail/go').exists(): time.sleep(0.02)\n")
        for command in (("proof", "--check-acceptance"), ("verify",)):
            a = self.tr("new", "spend", "--check-command", f"{PY} slow.py", "--deliverable", "s.txt").stdout.split("Active task: ")[1].split()[0]
            self.tr("context")
            self.tr(*spend)
            p = subprocess.Popen(self.argv(*command), cwd=self.d, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **FLAGS)
            self.procs.append(p)
            self.wait_for("began-slow", p)
            second = self.tr(*spend, ok=False)
            self.finish(p)
            (self.d / ".taskrail" / "began-slow").unlink()
            ran = 1 + (second.returncode == 0)
            self.assertEqual(self.task(a)["execution"]["tokens_used"], 5 * ran)
            self.assertIn("another command", second.stderr)

    def dispatch(self, task, command, before="", proof=True):
        """One `queue dispatch` in a process of its own; `before` is code that runs in it first. Returns the receipt."""
        plan = {"items": [{"task_id": task, "goal": "g", "expected_adapter": {"name": "own", "configured": True, "command": command}}]}
        code = f"import json, pathlib\nfrom taskrail import cli\nroot = cli.current_root()\n{before}\nr = cli.dispatch_queue_adapter(root, {plan!r}, quiet=True, run_proof={proof})\nprint('@' + json.dumps(r))"
        r = subprocess.run([sys.executable, "-c", code], cwd=self.d, env=self.env, capture_output=True, text=True, timeout=90, **FLAGS)
        self.assertIn("@", r.stdout, r.stderr)
        return json.loads(r.stdout.split("@", 1)[1])

    def test_a_dispatch_receipt_reports_the_proof_it_made_and_no_other(self):
        a = self.new("a.txt")
        other = ("real = cli.command_proof\ndef then_another(args):\n    try: return real(args)\n    finally:\n        p = cli.task_artifact_path(root, 'proof.json', args.task_id)\n"
                 "        d = json.loads(p.read_text()); d['policy']['status'] = 'of another run'; p.write_text(json.dumps(d))\ncli.command_proof = then_another")
        r = self.dispatch(a, f"{PY} work.py a.txt mine 0", other)
        self.assertEqual((r["proof_ran"], r["proof_policy_status"], r["proof_return_code"]), (True, "pass", 0))
        (self.d / "lose.py").write_text("import pathlib\nfor p in pathlib.Path('.taskrail').rglob('context.json'): p.unlink()\nprint('gone')\n")
        r = self.dispatch(a, f"{PY} lose.py")  # the packet of the first dispatch is still there
        self.assertEqual((r["proof_ran"], r["status"], r["proof_path"]), (False, "failed", None))
        self.assertIn("context.json", r["error"])

    def test_a_dispatch_that_started_no_worker_does_not_report_the_run_before_it(self):
        a = self.new("a.txt", "mine", "--max-tokens", "5")
        (self.d / "spend.py").write_text("import json, os\njson.dump({'tokens': 5}, open(os.environ['TASKRAIL_USAGE_FILE'], 'w'))\nprint('done')\n")
        self.assertEqual(self.dispatch(a, f"{PY} spend.py", proof=False)["tokens"], 5)
        r = self.dispatch(a, f"{PY} spend.py", proof=False)  # refused: nothing is left of the limit
        self.assertNotEqual(r["return_code"], 0)
        self.assertEqual([r[k] for k in ("tokens", "usage_status", "run_meta_path", "stdout_path", "artifact_path")], [None] * 5)

    def test_the_copy_of_the_active_task_always_belongs_to_the_active_task(self):
        import threading
        from unittest import mock
        from taskrail import cli
        a, b = self.new("a.txt"), self.new("b.txt")
        self.use(a)
        real, started = cli.write_json, []
        def slow(path, data):
            if path.name == "task.json" and data["id"] == a and not started:  # b is selected just before a's copy is written
                started.append(threading.Thread(target=cli.write_task, args=(self.d, self.task(b))))
                started[0].start(); started[0].join(1)
            real(path, data)
        with mock.patch.object(cli, "write_json", slow):
            cli.save_task(self.d, self.task(a))
            started[0].join(30)
        self.assertEqual((cli.active_task_id(self.d), json.loads((self.d / ".taskrail" / "task.json").read_text())["id"]), (b, b))

    def test_check_output_is_stored_with_the_task_it_belongs_to(self):
        a = self.new("a.txt")
        self.tr(*self.cmd("a.txt"))
        b = self.new("b.txt")
        self.tr("proof", "--task", a, "--check-acceptance")
        found = {t: list((self.d / ".taskrail" / "task-artifacts" / t).rglob("check.json")) for t in (a, b)}
        self.assertEqual({t: len(x) for t, x in found.items()}, {a: 1, b: 0})
        self.assertFalse(list((self.d / ".taskrail" / "artifacts").glob("check-*")))  # the copies there are the active task's

    def test_a_verified_task_is_not_credited_with_the_work_that_replaced_its_own(self):
        (self.d / "exists.py").write_text("import pathlib, sys\nsys.exit(not pathlib.Path('a.txt').exists())\n")
        a = self.tr("new", "any a.txt", "--check-command", f"{PY} exists.py", "--deliverable", "a.txt").stdout.split("Active task: ")[1].split()[0]
        self.tr("context")
        self.tr(*self.cmd("a.txt"))
        self.assertEqual(self.proof(a)["status"], "verified")
        self.assertEqual(self.proof(a)["status"], "verified")  # again, unchanged
        b = self.new("a.txt", "mine", "--check-command", f"{PY} -c pass")
        self.tr(*self.cmd("a.txt", "other"))
        rec = self.proof(a)
        self.assertEqual(rec["status"], "inconclusive")  # the new file passes a's check, but it is b's work
        self.assertIn(b, " ".join(rec["reasons"]))
        (self.d / "a.txt").write_text("mine")  # what was verified is back
        self.assertEqual(self.proof(a)["status"], "verified")

    def test_verified_contents_are_those_the_checks_saw_and_each_changed_file_counts_alone(self):
        from taskrail import verify, writers
        state = self.d / ".taskrail"
        x = self.new("x.txt", "mine", "--deliverable", "y.txt")
        (self.d / "x.txt").write_text("mine"); (self.d / "y.txt").write_text("mine")  # by hand, no run
        writers.before_checks(self.d, state, x)
        art = verify.bound_artifacts(self.d, {"deliverables": ["x.txt", "y.txt"]})[0]
        self.new("z.txt")
        self.tr(*self.cmd("x.txt", "other"))  # between the check and the credit
        writers.credited(state, x, art)
        self.assertNotEqual(self.proof(x)["status"], "verified")
        (self.d / "y.txt").write_text("edited")
        writers.before_checks(self.d, state, x)
        self.assertIn("x.txt", writers.foreign_changes(self.d, state, x) or "")
        (self.d / "x.txt").write_text("mine")
        self.assertEqual(self.proof(x)["status"], "verified")

    # ---- a task that starts during another one works on a private copy
    def anything(self, name):
        """A task whose check accepts any content of its file: only TaskRail can notice whose content it is."""
        (self.d / "exists.py").write_text("import pathlib, sys\nsys.exit(not pathlib.Path(sys.argv[1]).exists())\n")
        out = self.tr("new", "any " + name, "--check-command", f"{PY} exists.py {name}", "--deliverable", name).stdout
        self.tr("context")
        return out.split("Active task: ")[1].split()[0]

    def nothing_left(self):
        self.assertFalse((self.d / ".taskrail" / "copies").exists())
        self.assertEqual(list((self.d / ".taskrail" / "writers" / "claims").glob("*")), [])

    def test_breaking_the_declaration_first_started(self):
        b = self.anything("b.txt")
        p = self.start("b.txt", "b", 60, "a.txt=foreign")
        a = self.anything("a.txt")
        self.tr(*self.cmd("a.txt"))
        self.assertEqual(((self.d / "a.txt").read_text(), self.proof(a)["status"]), ("mine", "verified"))
        self.finish(p)  # now b's worker writes a's delivered file
        rec = self.proof(a)
        self.assertEqual(rec["status"], "inconclusive")
        self.assertIn(b, " ".join(rec["reasons"]))
        rec = self.proof(b)
        self.assertEqual(rec["status"], "inconclusive")
        self.assertIn("a.txt", " ".join(rec["reasons"]))
        self.nothing_left()

    def test_breaking_the_declaration_second_started(self):
        a = self.anything("a.txt")
        p = self.start("a.txt")
        b = self.anything("b.txt")
        r = self.tr(*self.cmd("b.txt", "b", 0, "a.txt=foreign", "work.py=broken", "extra.txt=x"))
        self.assertFalse((self.d / "a.txt").exists() or (self.d / "extra.txt").exists())
        self.assertEqual((self.d / "work.py").read_text(), WORK)
        self.assertIn("extra.txt", r.stderr)
        self.assertEqual(self.task(b)["execution"]["last_run"]["discarded_changes"], ["a.txt", "extra.txt", "work.py"])
        self.finish(p)
        self.assertEqual((self.d / "a.txt").read_text() + (self.d / "b.txt").read_text(), "mineb")
        self.assertEqual([self.proof(x)["status"] for x in (a, b)], ["verified", "verified"])
        self.nothing_left()

    def test_a_target_that_changed_meanwhile_is_a_conflict(self):
        a = self.anything("a.txt")
        (self.d / "a.txt").write_text("before")
        self.anything("b.txt")
        pb = self.start("b.txt", "b")
        self.use(a)
        pa = self.start("a.txt")
        (self.d / "a.txt").write_text("changed")
        out = self.finish(pa, pb)[0]
        self.assertNotEqual(pa.returncode, 0)
        self.assertIn("Conflict", out)
        self.assertEqual((self.d / "a.txt").read_text(), "changed")
        self.assertEqual(self.proof(a)["status"], "inconclusive")
        self.nothing_left()

    def test_a_delivery_is_not_blamed_on_the_worker_in_the_project(self):
        old = self.anything("a.txt")
        self.tr(*self.cmd("a.txt", "old"))
        self.assertEqual(self.proof(old)["status"], "verified")
        b = self.anything("b.txt")
        p = self.start("b.txt")
        a = self.anything("a.txt")
        self.tr(*self.cmd("a.txt", "new"))
        self.finish(p)
        self.assertEqual([self.proof(x)["status"] for x in (a, b, old)], ["verified", "verified", "inconclusive"])

    def test_a_stop_in_the_middle_of_a_delivery_keeps_the_old_file(self):
        from unittest import mock
        from taskrail import projectcopy, writers
        state = self.d / ".taskrail"
        (self.d / "a.txt").write_text("old")
        self.anything("b.txt"); p = self.start("b.txt")
        a = self.anything("a.txt")
        real = projectcopy._move
        def stopped(src, dst):
            real(src, dst)
            if dst.parent.name == "old":
                raise SystemExit(143)
        with self.assertRaises(SystemExit), writers.claim(self.d, state, a, "run-1", 60) as held:
            (held.cwd / "a.txt").write_text("new"); held.ran = True
            with mock.patch.object(projectcopy, "_move", stopped):
                held.deliver()
        self.assertEqual((self.d / "a.txt").read_text(), "old")
        self.finish(p); self.nothing_left()

    def test_a_worker_that_failed_or_ran_out_of_time_delivers_nothing(self):
        (self.d / "a.txt").write_text("good")
        (self.d / "half.py").write_text("import json, os, sys, time\njson.dump({'tokens': 5}, open(os.environ['TASKRAIL_USAGE_FILE'], 'w'))\nopen('a.txt', 'w').write('ha')\nprint('x', flush=True)\nif sys.argv[1:]: time.sleep(60)\nsys.exit(3)\n")
        self.anything("b.txt")
        p = self.start("b.txt")
        for extra, state, why in (((), "blocked", "exit code 3"), (("late",), "killed", "time limit")):
            a = self.new("a.txt", "good", "--max-minutes", "0.05")
            r = self.tr("run", "--adapter", "shell", "--command", " ".join([f"{PY} half.py", *extra]), ok=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual((self.d / "a.txt").read_text(), "good")
            ex = self.task(a)["execution"]
            self.assertEqual((ex["state"], ex["tokens_used"]), (state, 5))
            self.assertIn(why, ex["last_run"]["not_delivered"]); self.assertIn("Nothing was delivered", r.stderr)
            self.assertNotEqual(self.proof(a)["status"], "verified")  # the check would accept the file, but this run did not make it
        self.finish(p); self.nothing_left()

    def test_a_worker_that_changed_nothing_gets_no_credit(self):
        (self.d / "x.txt").write_text("somebody's")
        self.anything("b.txt")
        p = self.start("b.txt")
        for name, why in (("x.txt", "changed none"), ("y.txt", "left no usable")):
            t = self.anything(name)
            r = self.tr(*self.cmd(name, "-"), ok=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(why, r.stderr)
            self.assertNotEqual(self.proof(t)["status"], "verified")
        t = self.anything("x.txt")
        (self.d / "same.py").write_text("import pathlib\np = pathlib.Path('x.txt')\np.write_text(p.read_text())\nprint('written')\n")
        self.tr("run", "--adapter", "shell", "--command", f"{PY} same.py")  # the same contents, but written by this worker
        self.assertEqual(self.proof(t)["status"], "verified")
        self.finish(p)

    def test_a_delivery_that_cannot_be_taken_back_at_once_is_tried_again(self):
        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("needs folder permissions that hold for this user")
        from unittest import mock
        from taskrail import projectcopy, writers
        state = self.d / ".taskrail"
        for n in ("a", "b"):
            (self.d / n).mkdir(); (self.d / n / "r").write_text("old")
        self.anything("w.txt"); p = self.start("w.txt")
        t = self.new("a/r", "old", "--deliverable", "b/r")
        real, calls = projectcopy._move, []
        def stopped(src, dst):
            real(src, dst); calls.append(dst)
            if len(calls) == 4:
                os.chmod(self.d / "b", 0o500)
                raise SystemExit(143)
        with self.assertRaises(SystemExit), writers.claim(self.d, state, t, "run-1", 60) as held:
            for n in ("a", "b"):
                (held.cwd / n / "r").write_text("new")
            held.ran = True
            with mock.patch.object(projectcopy, "_move", stopped):
                held.deliver()
        self.assertEqual([(self.d / n / "r").read_text() for n in ("a", "b")], ["old", "new"])  # each file for itself
        self.assertEqual(json.loads((state / "writers" / "claims" / "run-1.json").read_text())["delivery"]["left"], ["b/r"])
        self.assertIn("could not be taken back", self.tr(*self.cmd("a/r"), ok=False).stderr)
        os.chmod(self.d / "b", 0o700)
        row = state / "writers" / "claims" / "run-1.json"  # the runner is gone
        row.write_text(json.dumps({**json.loads(row.read_text()), "started": "Wed Jan  1 00:00:00 2020"}))
        writers.clean(self.d, state)
        self.assertEqual((self.d / "b" / "r").read_text(), "old")
        self.finish(p); self.nothing_left()

    @unittest.skipIf(os.name == "nt", "creating links needs a privilege there")
    def test_links_never_lead_a_delivery_or_a_copied_worker_out_of_the_project(self):
        from unittest import mock
        from taskrail import projectcopy
        out = tempfile.TemporaryDirectory(); self.addCleanup(out.cleanup); outside = Path(out.name)
        (outside / "r").write_text("outside")
        self.anything("b.txt"); p = self.start("b.txt")
        os.symlink(outside, self.d / "cache")
        self.anything("a.txt")
        self.assertIn("Wait until that task ends", self.tr(*self.cmd("a.txt", "x", 0, "cache/r=broken"), ok=False).stderr)
        self.assertEqual((outside / "r").read_text(), "outside")
        self.finish(p)
        root, place, plans = self.d, self.d / ".taskrail" / "copies" / "r", []
        real = projectcopy._move
        for swap_first in (True, False):
            (root / "out").mkdir(); (root / "out" / "r").write_text("old")
            (place / "project" / "out").mkdir(parents=True); (place / "project" / "out" / "r").write_text("new")
            base = projectcopy.digests(root, ["out/r"])
            def swap():
                os.rename(root / "out", root / "gone"); os.symlink(outside, root / "out")
            def move(src, dst):
                real(src, dst); swap()
                raise OSError("stop")
            if swap_first:  # after the comparison, directly before the first move
                ok = projectcopy.deliver(root, place, base, lambda plan: plans.append(plan) or (swap() if len(plans) == 1 else None))[0]
            else:
                with mock.patch.object(projectcopy, "_move", move):
                    ok = projectcopy.deliver(root, place, base, plans.append)[0]
            self.assertFalse(ok)
            self.assertEqual((sorted(os.listdir(outside)), (outside / "r").read_text()), (["r"], "outside"))
            self.assertEqual(plans[-1]["left"], ["out/r"])
            (root / "out").unlink(); os.rename(root / "gone", root / "out")
            self.assertEqual(projectcopy.undo(root, place, plans[-1]), [])
            self.assertEqual((root / "out" / "r").read_text(), "old")
            projectcopy.remove(place); (root / "out" / "r").unlink(); (root / "out").rmdir()

    def test_only_a_real_repository_above_the_project_prevents_a_copy(self):
        from taskrail import projectcopy
        inner = self.d / "inner"; inner.mkdir()
        (self.d / ".git").mkdir()  # empty: Git does not see a repository here
        projectcopy.check(inner, ["a.txt"], "shell", "echo")
        (self.d / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        with self.assertRaises(projectcopy.NoCopy):
            projectcopy.check(inner, ["a.txt"], "shell", "echo")
        (self.d / ".git" / "HEAD").unlink(); (self.d / ".git").rmdir(); (self.d / ".git").write_text("gitdir: elsewhere\n")
        with self.assertRaises(projectcopy.NoCopy):
            projectcopy.check(inner, ["a.txt"], "shell", "echo")

    def test_outputs_with_two_spellings_of_one_path_take_turns(self):
        from taskrail import projectcopy
        (self.d / "Out").mkdir()
        for declared in (["Out", "out/report"], ["a.txt", "A.txt"], ["out/x"] if os.name == "nt" else ["n.txt", "N.txt/x"]):
            with self.assertRaises(projectcopy.NoCopy) as e:
                projectcopy.check(self.d, declared, "shell", "echo")
            self.assertIn("spelled differently", str(e.exception))

    def test_a_proof_reads_the_run_after_it_holds_the_files(self):
        a = self.new("a.txt")
        self.tr(*self.cmd("a.txt"))
        first = self.task(a)["execution"]["last_run"]["id"]
        code = f"""import argparse, contextlib, json
from taskrail import cli, writers
real = writers.checking
@contextlib.contextmanager
def later(root, state, task_id):
    p = cli.task_file_path(root, task_id); t = json.loads(p.read_text()); t['execution']['last_run']['id'] = 'run-2'; p.write_text(json.dumps(t))
    with real(root, state, task_id): yield
writers.checking = later
try: cli.command_proof(argparse.Namespace(check_acceptance=True, strict=False, summary=None, task_id={a!r}, run_id={first!r}))
except cli.RunReplaced: print('replaced')"""
        r = subprocess.run([sys.executable, "-c", code], cwd=self.d, env=self.env, capture_output=True, text=True, timeout=60, **FLAGS)
        self.assertIn("replaced", r.stdout, r.stderr)

    def test_a_missing_context_is_never_replaced_by_another_tasks(self):
        from taskrail import cli
        a, b = self.new("a.txt"), self.new("b.txt")
        self.use(a)
        for p in (self.d / ".taskrail" / "task-artifacts" / a / "context.json", self.d / ".taskrail" / "context.json"):
            p.unlink()
        path = cli.task_manifest_path(self.d, self.task(a))
        self.use(b)
        self.assertFalse(path.exists())

    @unittest.skipIf(os.name == "nt", "creating links needs a privilege there")
    def test_the_script_that_is_checked_is_the_one_the_copy_starts(self):
        from unittest import mock
        from taskrail import authorization
        (self.d / "ok.py").write_text("1"); (self.d / "other.py").write_text("2"); os.symlink("ok.py", self.d / "run.py")
        copy = self.d / "copy"; copy.mkdir()
        (copy / "ok.py").write_text("1"); (copy / "other.py").write_text("2"); os.symlink("other.py", copy / "run.py")
        with mock.patch.dict(os.environ, self.env, clear=True):
            authorization.grant(self.d, commands=["python3 run.py"])
            with self.assertRaises(SystemExit):
                authorization.require_same_files(self.d, copy, "python3 run.py")

    def test_no_worker_can_swap_a_file_while_it_is_being_checked(self):
        (self.d / "slow.py").write_text("import os, pathlib, time\nm = pathlib.Path(os.environ['TEST_MARKS'])\n(m / 'began-slow').write_text('')\nend = time.time() + 60\n"
                                        "while time.time() < end and not (m / 'go').exists(): time.sleep(0.02)\n")
        self.anything("a.txt")
        self.tr("new", "slow", "--check-command", f"{PY} slow.py", "--deliverable", "s.txt"); self.tr("context")
        (self.d / "s.txt").write_text("mine")
        for command in (("proof", "--check-acceptance"), ("verify",)):
            slow = self.tr("tasks", "list").stdout and (self.d / ".taskrail" / "active-task").read_text().strip()
            p = subprocess.Popen(self.argv(*command), cwd=self.d, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **FLAGS)
            self.procs.append(p); self.wait_for("began-slow", p)
            self.anything("s.txt")
            r = self.tr(*self.cmd("s.txt", "swapped"), ok=False)
            self.assertIn("being checked", r.stderr); self.assertEqual((self.d / "s.txt").read_text(), "mine")
            self.anything("c.txt")
            self.assertIn("private copy", self.tr(*self.cmd("c.txt", "c", 0, "s.txt=swapped")).stderr)  # separate work goes on
            self.assertEqual((self.d / "s.txt").read_text(), "mine")
            self.finish(p); (self.d / ".taskrail" / "began-slow").unlink()
            self.use(slow)
        self.anything("s.txt")
        p = self.start("s.txt")
        self.use(slow)
        r = self.tr("proof", "--check-acceptance", ok=False)
        self.assertIn("both write s.txt", r.stderr)
        self.finish(p); self.nothing_left()

    def test_a_context_from_an_older_version_stays_with_its_task(self):
        from taskrail import cli
        a, b = self.new("a.txt"), self.new("b.txt")
        self.use(a)
        (self.d / ".taskrail" / "task-artifacts" / a / "context.json").unlink()  # older versions kept only the copy at the top
        top = self.d / ".taskrail" / "context.json"
        top.write_text(json.dumps({**json.loads(top.read_text()), "whose": "a"}))
        path = cli.task_manifest_path(self.d, self.task(a))
        self.use(b)
        self.assertEqual(json.loads(path.read_text()).get("whose"), "a")

    def test_a_run_that_has_delivered_is_finished_before_its_command_ends(self):
        from taskrail import writers
        state = self.d / ".taskrail"
        b, a = self.anything("b.txt"), self.anything("a.txt")
        with writers.claim(self.d, state, b, "run-b", 60) as first:
            first.ran = True
            with writers.claim(self.d, state, a, "run-a", 60) as second:
                (second.cwd / "a.txt").write_text("mine"); second.ran = True
                second.deliver()
                writers._finish(self.d, state, first.row, writers._sweep(self.d, state), record=True)  # b ends here
        self.assertIsNone(writers.foreign_changes(self.d, state, b, "run-b"))
        self.assertIsNone(writers.foreign_changes(self.d, state, a, "run-a"))

    def test_a_copied_run_that_delivers_nothing_does_not_take_the_blame_of_another(self):
        c = self.anything("x.txt")
        self.tr(*self.cmd("x.txt"))
        self.assertEqual(self.proof(c)["status"], "verified")
        a = self.anything("y.txt")
        p = self.start("y.txt")
        (self.d / "x.txt").write_text("by a's worker")
        self.anything("x.txt")
        self.assertIn("may be that task's work", self.tr(*self.cmd("x.txt", "-"), ok=False).stderr)
        self.finish(p)
        rec = self.proof(a)
        self.assertEqual(rec["status"], "inconclusive")
        self.assertIn("x.txt", " ".join(rec["reasons"]))

    def test_a_killed_run_leaves_no_copy_and_delivers_nothing(self):
        self.anything("b.txt")
        pb = self.start("b.txt")
        a = self.anything("a.txt")
        pa = self.start("a.txt")
        self.assertIn("copies", (self.d / ".taskrail" / "began-a").read_text())
        pa.kill(); pa.communicate()
        self.tr("status")
        self.assertFalse((self.d / ".taskrail" / "copies").exists())
        self.finish(pb)
        time.sleep(0.5)
        self.assertFalse((self.d / "a.txt").exists() or (self.d / ".taskrail" / "ended-a").exists())
        self.tr(*self.cmd("a.txt"))
        self.assertEqual(self.proof(a)["status"], "verified")
        self.nothing_left()

    def test_where_no_copy_is_possible_the_tasks_take_turns(self):
        self.anything("b.txt")
        p = self.start("b.txt")
        self.anything("a.txt")
        def refused(why):
            r = self.tr(*self.cmd("a.txt"), ok=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(why, r.stderr); self.assertIn("Wait until that task ends and run this one later", r.stderr)
            self.assertFalse((self.d / "a.txt").exists() or (self.d / ".taskrail" / "copies").exists())
        self.assertTrue(p.poll() is None)
        self.env["TASKRAIL_COPY_MAX_FILES"] = "2"
        refused("larger than 2 files")
        del self.env["TASKRAIL_COPY_MAX_FILES"]
        (self.d / ".git").write_text("gitdir: /somewhere/.git/worktrees/x\n")
        refused("worktree")
        (self.d / ".git").unlink()
        if os.name != "nt":
            with tempfile.TemporaryDirectory() as t:
                os.symlink(self.d, Path(t, "alias")); os.symlink(Path(t, "alias"), self.d / "way")
                refused("way is a link")
                (self.d / "way").unlink()
            os.mkfifo(self.d / "pipe")
            refused("special file")
            (self.d / "pipe").unlink()
        self.env["TASKRAIL_COPY_MAX_FILES"] = "2"
        self.finish(p)
        self.tr(*self.cmd("a.txt"))  # alone it needs no copy, so no limit applies
        self.assertEqual((self.d / ".taskrail" / "began-a").read_text(), str(self.d))

    def test_permission_usage_and_evidence_of_a_copied_run_belong_to_the_project(self):
        (self.d / "spend.py").write_text("import json, os, pathlib\nassert os.environ['TASKRAIL_MAX_TOKENS'] == '50'\njson.dump({'tokens': 5}, open(os.environ['TASKRAIL_USAGE_FILE'], 'w'))\npathlib.Path('a.txt').write_text('mine')\nprint(os.getcwd())\n")
        self.anything("b.txt")
        p = self.start("b.txt")
        a = self.new("a.txt", "mine", "--max-tokens", "50")
        self.tr("authorize", "--command", f"{PY} spend.py", "--max-tokens", "50", "--yes")
        self.env["TASKRAIL_CONTEXT"] = "mcp"
        r = self.tr("run", "--adapter", "shell", "--command", f"{PY} spend.py x", ok=False)
        self.assertIn("Not authorized", r.stderr)
        self.tr("run", "--adapter", "shell", "--command", f"{PY} spend.py")
        ex = self.task(a)["execution"]
        self.assertEqual((ex["tokens_used"], ex["last_run"]["command"], ex["last_run"]["private_copy"]), (5, f"{PY} spend.py", True))
        self.assertIn("copies", Path(ex["last_run"]["stdout_path"]).read_text())
        self.assertNotIn("copies", ex["last_run"]["stdout_path"])
        self.finish(p)
        self.nothing_left()

    def test_a_delivery_that_fails_or_is_cut_off_is_taken_back(self):
        from unittest import mock
        from taskrail import projectcopy
        root, place, plans = self.d, self.d / ".taskrail" / "copies" / "r", []
        for name in ("x", "y"):
            (root / name).write_text("old")
        base = projectcopy.digests(root, ["x", "y"])
        real, calls = projectcopy._move, []
        def cut_off(src, dst):  # killed between the two halves of a move
            calls.append(dst)
            if len(calls) == 4 and os.name != "nt":
                os.link(src, dst)
            if len(calls) == 4:
                raise KeyboardInterrupt
            real(src, dst)
        (place / "project").mkdir(parents=True)
        for name in ("x", "y"):
            (place / "project" / name).write_text("new")
        with mock.patch.object(projectcopy, "_move", cut_off), self.assertRaises(KeyboardInterrupt):
            projectcopy.deliver(root, place, base, plans.append)
        self.assertEqual(projectcopy.undo(root, place, plans[-1]), [])
        self.assertEqual([(root / n).read_text() for n in ("x", "y")], ["old", "old"])
        projectcopy.remove(place)
        for error in (OSError, KeyboardInterrupt):
            (place / "project").mkdir(parents=True)
            for name in ("x", "y"):
                (place / "project" / name).write_text("new")
            calls.clear()
            def move(src, dst):
                calls.append(dst)
                if len(calls) == 4:
                    raise error("stop")
                real(src, dst)
            with mock.patch.object(projectcopy, "_move", move):
                try:
                    self.assertFalse(projectcopy.deliver(root, place, base, plans.append)[0])
                except KeyboardInterrupt:  # as after a kill: the next command finds the plan
                    self.assertEqual((root / "x").read_text(), "new")
                    projectcopy.undo(root, place, plans[-1])
            self.assertEqual([(root / n).read_text() for n in ("x", "y")], ["old", "old"])
            self.assertTrue(projectcopy.remove(place))

    # ---- crash of the holder
    def test_a_task_does_not_start_again_next_to_its_own_worker_that_outlived_its_runner(self):
        a = self.new("a.txt")
        p = self.start("a.txt", "first")
        p.kill(); p.communicate()
        r = self.tr(*self.cmd("a.txt", "second"), ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("still running", r.stderr)
        (self.d / ".taskrail" / "go").write_text("")
        end = time.time() + 30
        while not (self.d / ".taskrail" / "ended-a").exists() and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.5)
        self.tr(*self.cmd("a.txt", "mine"))
        self.assertEqual(self.proof(a)["status"], "verified")

    def test_a_killed_run_does_not_block_and_its_changes_are_still_noticed(self):
        a = self.new("a.txt")
        self.tr(*self.cmd("a.txt", "-"))
        b = self.new("b.txt")
        p = self.start("b.txt", wait=1.5)
        p.kill(); p.communicate()
        (self.d / "a.txt").write_text("mine")
        end = time.time() + 30
        while not (self.d / ".taskrail" / "ended-b").exists() and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.5)
        self.new("b.txt", "third")
        self.tr(*self.cmd("b.txt", "third"))
        rec = self.proof(a)
        self.assertEqual(rec["status"], "inconclusive")
        self.assertIn(b, " ".join(rec["reasons"]))

    def test_a_reused_process_number_or_an_ended_time_limit_is_not_a_holder(self):
        from taskrail import proctree, writers
        import platform
        me = {"host": platform.node(), "pid": os.getpid(), "started": proctree.started(os.getpid())}
        self.assertTrue(writers._live(me))
        self.assertFalse(writers._live({**me, "started": "Wed Jan  1 00:00:00 2020"}))
        orphan = {**me, "started": "Wed Jan  1 00:00:00 2020", "worker": os.getpid(), "worker_started": me["started"]}
        self.assertTrue(writers._live({**orphan, "until": time.time() + 60}))
        self.assertFalse(writers._live({**orphan, "until": time.time() - 1}))

    def test_a_worker_that_uses_taskrail_itself_is_not_refused(self):
        inner = [self.argv("new", "inner", "--check-command", f"{PY} check.py i.txt x"), self.argv("context"), self.argv("run", "--adapter", "shell", "--command", f"{PY} work.py i.txt x 0")]
        (self.d / "outer.py").write_text(f"import subprocess, sys\nfor a in {inner!r}:\n    r = subprocess.run(a)\n    if r.returncode: sys.exit(r.returncode)\n", encoding="utf-8")
        self.new("o.txt", declare=False)
        self.tr("run", "--adapter", "shell", "--command", f"{PY} outer.py")
        self.assertTrue((self.d / "i.txt").exists())


if __name__ == "__main__":
    unittest.main()
