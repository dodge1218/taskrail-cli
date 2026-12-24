"""Regression tests for defects found by a second security inventory. Each one fails on the code before its fix (synthetic data only)."""
from __future__ import annotations

import contextlib
import io
import json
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
from taskrail import boundary, bounded, cli, guarded, interrupts, ledgerio, onboard, profiles, router, routing, usage_wrap, verify  # noqa: E402
from test_trust_boundary import Workspace  # noqa: E402

DEEP, HUGE = "[" * 100_000, '{"n": ' + "9" * 5000 + "}"


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.d = pathlib.Path(t.name).resolve()


class SealedContracts(Workspace):
    def edit_checks(self, tid, command):
        path = self.state("tasks", f"{tid}.json")
        task = json.loads(path.read_text(encoding="utf-8"))
        for c in task["acceptance_checks"]:
            c["command"] = command
        path.write_text(json.dumps(task), encoding="utf-8")

    def test_run_does_not_freeze_a_deleted_sealed_contract_again(self):
        strong, weak = self.script("strong.py", "raise SystemExit(1)\n"), self.script("weak.py", "raise SystemExit(0)\n")
        tid = self.new_task(env=self.owner, check_cmd=strong)
        shutil.rmtree(self.state("contracts"))
        self.edit_checks(tid, weak)
        done = self.cli("run", "--dry", env=self.owner, check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("sealed earlier", done.stdout + done.stderr)
        self.assertFalse(list(self.work.rglob("contracts/**/v*.json")))
        self.assertNotEqual(self.cli("proof", "--check-acceptance", "--strict", env=self.owner, check=False).returncode, 0)
        self.cli("contract", "freeze", "--reason", "owner accepts", env=self.owner)  # the deliberate way still works
        self.cli("run", "--dry", env=self.owner)

    def test_an_older_sealed_contract_cannot_be_brought_back(self):
        weak, strong = self.script("weak.py", "raise SystemExit(0)\n"), self.script("strong.py", "raise SystemExit(1)\n")
        tid = self.new_task(env=self.owner, check_cmd=weak)
        self.edit_checks(tid, strong)
        self.cli("contract", "freeze", "--reason", "stronger", env=self.owner)
        next(self.state("contracts").rglob("v2.json")).unlink()
        self.edit_checks(tid, weak)
        done = self.cli("run", "--dry", env=self.owner, check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("older version", done.stdout + done.stderr)
        self.assertNotEqual(self.cli("proof", "--check-acceptance", "--strict", env=self.owner, check=False).returncode, 0)
        self.cli("contract", "freeze", "--reason", "owner goes back", env=self.owner)
        self.cli("run", "--dry", env=self.owner)
        self.cli("proof", "--check-acceptance", "--strict", env=self.owner)

    def test_a_forged_contract_is_replaced_and_never_sealed(self):
        strong, weak = self.script("strong.py", "raise SystemExit(1)\n"), self.script("weak.py", "raise SystemExit(0)\n")
        self.new_task(env=self.owner, check_cmd=strong)
        v1 = next(self.state("contracts").rglob("v1.json"))
        forged = json.loads(v1.read_text(encoding="utf-8"))  # it names the task's digest, but asks for less
        for c in forged["acceptance"]:
            c["command"] = weak
        forged["version"] = 2
        forged["contract_sha"] = verify.sha({k: v for k, v in forged.items() if k != "contract_sha"})
        v1.with_name("v2.json").write_text(json.dumps(forged), encoding="utf-8")
        shown = self.cli("contract", "show", env=self.owner, check=False)
        self.assertNotEqual(shown.returncode, 0)
        self.assertIn("forged or edited", shown.stdout)
        frozen = json.loads(self.cli("contract", "freeze", "--reason", "accept", env=self.owner).stdout)
        self.assertEqual((frozen["version"], list(frozen["check_commands"].values()), frozen["problems"]), (3, [strong], []))
        self.cli("run", "--dry", env=self.owner)
        self.assertNotEqual(self.cli("proof", "--check-acceptance", "--strict", env=self.owner, check=False).returncode, 0, "the forged check was used")

    def test_a_deeply_nested_usage_file_uses_up_the_budget(self):
        self.new_task("--max-tokens", "1000")
        worker = self.script("w.py", "import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write('[' * 100000)\nprint('x')\n")
        first = self.cli("run", "--adapter", "shell", "--command", worker, check=False)
        self.assertNotIn("Traceback", first.stderr)
        self.assertNotEqual(self.cli("run", "--adapter", "shell", "--command", worker, check=False).returncode, 0, "the next run was allowed")

    def test_an_undecodable_line_hides_no_attestation(self):
        tid = self.new_task()
        d = self.state(verify.VERIFICATIONS_DIR)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{tid}.attestations.jsonl").write_bytes(b'\xff\n{"verdict": "fail", "level": "L2", "by": "r"}\n')
        rows, skipped = verify._attestation_rows(self.state(), tid)
        self.assertEqual((len(rows), skipped), (1, 1))


class UsageReports(Temp):
    def test_metered_amount_from_a_hostile_file_is_unknown(self):
        for text in ("[]", "5", DEEP, '{"usd": -4}', '{"usd": Infinity}'):
            (self.d / "u.json").write_text(text, encoding="utf-8")
            self.assertIsNone(cli._usage_usd(self.d / "u.json"), text[:20])

    def test_wrapper_ignores_lines_it_cannot_parse_and_impossible_counts(self):
        t = usage_wrap.UsageTracker("codex")
        good = {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 5}}
        t.ingest(json.dumps(good), 0)
        for i, line in enumerate((DEEP, HUGE, '{"type": "turn.completed", "usage": {"input_tokens": -999999, "output_tokens": 0}}'), 1):
            t.ingest(line, i)
        self.assertEqual(t.total(), 105)

    def test_an_impossibly_large_count_stops_at_the_budget(self):
        for n in ("Infinity", "NaN", "2000000000000000", "1e400", "9" * 5000):
            t = usage_wrap.UsageTracker("codex")
            t.ingest('{"type": "turn.completed", "usage": {"input_tokens": 0, "output_tokens": %s}}' % n, 0)
            self.assertGreaterEqual(t.total(), 10**15, n)

    def test_wrapper_does_not_wait_for_a_process_that_holds_the_output_open(self):
        out = self.d / "late.txt"
        holder = f"import time; time.sleep(15); open({str(out)!r}, 'w').write('x')"
        worker = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {holder!r}]); print('done')"
        t0 = time.monotonic()
        done = subprocess.run([sys.executable, str(REPO / "taskrail" / "usage_wrap.py"), "--format", "codex", "--", sys.executable, "-c", worker],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "done"), done.stderr)
        self.assertLess(time.monotonic() - t0, 12)

    def test_budget_stop_reaches_a_process_whose_parent_has_exited(self):
        out = self.d / "late.txt"
        orphan = f"import time; time.sleep(4); open({str(out)!r}, 'w').write('x')"
        middle = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {orphan!r}], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"
        worker = (f"import json, subprocess, sys, time\nsubprocess.run([sys.executable, '-c', {middle!r}])\n"
                  "print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 500, 'output_tokens': 1}}), flush=True)\ntime.sleep(30)\n")
        env = {**os.environ, "TASKRAIL_MAX_TOKENS": "100", "TASKRAIL_USAGE_FILE": str(self.d / "u.json")}
        done = subprocess.run([sys.executable, str(REPO / "taskrail" / "usage_wrap.py"), "--format", "codex", "--", sys.executable, "-c", worker],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 3, done.stderr)
        time.sleep(5)
        self.assertFalse(out.exists(), "the orphaned process went on after the budget stop")


@unittest.skipUnless(os.name == "nt", "Windows program lookup")
class ProgramLookup(Temp):
    def test_a_program_in_the_current_directory_does_not_replace_git(self):
        shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", self.d / "git.exe")
        env = {k: v for k, v in os.environ.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
        env["PYTHONPATH"] = str(REPO)
        code = ("import subprocess, shutil, sys\n{}\np = subprocess.run(['git', '--version'], capture_output=True, text=True)\n"
                "print(p.stdout.startswith('git version'))")
        run = lambda first: subprocess.run([sys.executable, "-c", code.format(first)], cwd=self.d, env=env, capture_output=True, text=True).stdout.strip()
        self.assertEqual(run("pass"), "False", "the planted program was not picked up without TaskRail, so this test proves nothing")
        self.assertEqual(run("import taskrail"), "True")

    def test_older_pythons_do_not_find_it_there_either(self):
        real = shutil.which("git")
        with mock.patch.object(shutil, "which", return_value=".\\git.EXE"):  # what Python 3.10 and 3.11 answer
            self.assertEqual(os.path.normcase(boundary.which("git")), os.path.normcase(real))
            self.assertIsNone(boundary.which("no-such-program-x"))

    def test_planted_git_and_cmd_are_not_found_by_this_python(self):
        """The same with nothing mocked: this interpreter's own shutil.which and subprocess, for the two programs TaskRail starts by name."""
        for name in ("git", "cmd"):
            shutil.copy(pathlib.Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", self.d / f"{name}.exe")
        env = {k: v for k, v in os.environ.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
        env["PYTHONPATH"] = str(REPO)
        code = ("import os, subprocess\nfrom taskrail import boundary\n"
                "print(*[os.path.dirname(os.path.abspath(boundary.which(n))) != os.getcwd() for n in ('git', 'cmd')])\n"
                "print(subprocess.run(['cmd', '/c', 'echo real-cmd'], capture_output=True, text=True).stdout.strip())\n"
                "print(subprocess.run(['git', '--version'], capture_output=True, text=True).stdout.startswith('git version'))\n")
        done = subprocess.run([sys.executable, "-c", code], cwd=self.d, env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout.split("\n")[:3], ["True True", "real-cmd", "True"], done.stderr)

    def test_launched_shells_keep_their_own_lookup(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("NoDefaultCurrentDirectoryInExePath", None)
            boundary.ignore_current_directory_for_programs()
            self.assertNotIn("NODEFAULTCURRENTDIRECTORYINEXEPATH", {k.upper() for k in boundary.child_env("check")})
        with mock.patch.dict(os.environ, {"NoDefaultCurrentDirectoryInExePath": "1"}):  # the user's own setting is passed on
            self.assertIn("NODEFAULTCURRENTDIRECTORYINEXEPATH", {k.upper() for k in boundary.child_env("check")})


class LaunchEnvironments(Temp):
    SECRET = {"TASKRAIL_SEAL_KEY": "synthetic-key-0123456789", "MY_PROVIDER": "synthetic-provider", "X_API_KEY": "synthetic"}

    def test_remote_login_and_browser_get_no_keys(self):
        seen = []

        class Fake:
            stdout, returncode = ["go to https://accounts.google.com/x\n"], 0
            def __init__(s, argv, **kw): seen.append(kw.get("env"))
            def wait(s): return 0
        cfg = {"accounts": {"g": {"kind": "cli", "cmd": ["agy"], "host": "box"}}}
        with mock.patch.dict(os.environ, self.SECRET), mock.patch.object(onboard.subprocess, "Popen", Fake), mock.patch.object(onboard, "browser", lambda: ["b"]), \
                mock.patch.object(onboard.routing, "host_of", lambda *a: "box"), mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda: True)), \
                contextlib.redirect_stdout(io.StringIO()):
            onboard.login(cfg, "g", self.d)
        self.assertEqual(len(seen), 2)
        for env in seen:
            self.assertIsNotNone(env, "launched with the owner's whole environment")
            self.assertFalse({"TASKRAIL_SEAL_KEY", "X_API_KEY"} & set(env))

    @unittest.skipUnless(os.name == "nt", "mklink is Windows only")
    def test_link_helper_gets_no_keys(self):
        with mock.patch.dict(os.environ, self.SECRET), mock.patch.object(profiles.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            profiles._link_dir(self.d, self.d / "l")
        self.assertNotIn("TASKRAIL_SEAL_KEY", run.call_args.kwargs["env"])

    def test_supervisor_checks_do_not_see_a_custom_named_provider_key(self):
        show = self.d / "show.py"
        show.write_text("import os; print(os.environ.get('MY_PROVIDER'))", encoding="utf-8")
        ag = object.__new__(router.Agent)
        ag.acct = {"api_key_env": "MY_PROVIDER"}
        with mock.patch.dict(os.environ, self.SECRET):
            self.assertIn("synthetic-provider", bounded._run_cmd(self.d, f"python {show.as_posix()}")[1])  # control: the name alone gives nothing away
            self.assertEqual(bounded._run_cmd(self.d, f"python {show.as_posix()}", scrub_names=router.key_names(ag))[1].strip(), "None")
        self.assertIn("scrub_names=key_names(self.ag)", (REPO / "taskrail" / "bounded.py").read_text(encoding="utf-8"))


class Ledger(Temp):
    def test_a_short_write_is_completed(self):
        real = os.write
        with mock.patch.object(ledgerio.os, "write", lambda fd, data: real(fd, data[:10])):
            ledgerio.append_line(self.d / "l.jsonl", json.dumps({"usd": 0.5, "id": "a" * 40}))
        self.assertEqual([r["usd"] for r in ledgerio.read_ledger(self.d / "l.jsonl")[0]], [0.5])
        with mock.patch.object(ledgerio.os, "write", lambda fd, data: 0), self.assertRaises(OSError):
            ledgerio.append_line(self.d / "l.jsonl", "{}")

    def test_the_first_reservation_after_a_torn_line_sees_it(self):
        p = self.d / "l.jsonl"
        p.write_text('{"usd": 0.9, "id": "x"', encoding="utf-8")
        with self.assertRaises(ledgerio.LedgerUnreliable):
            ledgerio.append_line(p, '{"usd": 0.5}', precheck=lambda: ledgerio.require_reliable(p, free=False))
        self.assertNotIn("0.5", p.read_text(encoding="utf-8"))

    def test_unparseable_rows_are_quarantined(self):
        p = self.d / "l.jsonl"
        p.write_text("\n".join([DEEP, HUGE, '{"usd": 1e300}', '{"usd": 0.25}']) + "\n", encoding="utf-8")
        rows, bad = ledgerio.read_ledger(p)
        self.assertEqual((len(rows), len(bad)), (1, 3))


class GuardState(Temp):
    def test_two_sessions_do_not_repeat_a_completed_write(self):
        ran, start = [], threading.Barrier(2)
        plan = {"steps": [{"id": "deploy", "cmd": "make deploy", "effect": "write"}]}

        def session():
            state = guarded.TaskState(self.d / "state.json")  # both read the state before either one runs
            start.wait(20)
            guarded.run_plan(plan, root=self.d / "ws", policy=guarded.Policy(), state=state,
                             exec_fn=lambda c, t: (ran.append(c), time.sleep(0.5), (0, "", ""))[2])
        (self.d / "ws").mkdir()
        ts = [threading.Thread(target=session) for _ in range(2)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(ran, ["make deploy"])
        self.assertEqual(json.loads((self.d / "state.json").read_text(encoding="utf-8"))["plans"], 2, "one session's record was lost")

    def test_the_worker_cannot_reset_a_session_through_the_state_file(self):
        ran, state = [], guarded.TaskState(self.d / "state.json")
        plan = {"steps": [{"id": "deploy", "cmd": "make deploy", "effect": "write"}]}
        run = lambda: guarded.run_plan(plan, root=self.d / "ws", policy=guarded.Policy(), state=state, exec_fn=lambda c, t: (ran.append(c), (0, "", ""))[1])
        (self.d / "ws").mkdir()
        run()
        for text in ('{"write_done": [], "steps_total": 0, "intent": [], "failed_plans": {}, "plans": 0}', "{}", None):
            state.path.unlink() if text is None else state.path.write_text(text, encoding="utf-8")
            run()
        self.assertEqual(ran, ["make deploy"])
        self.assertEqual(state.d["steps_total"], 1)

    def test_a_step_another_session_is_running_leaves_no_trace_when_it_fails(self):
        plan = {"steps": [{"id": "deploy", "cmd": "make deploy", "effect": "write"}]}
        other = {"steps": [{"id": "o", "cmd": "make other", "effect": "write"}]}
        ws = self.d / "ws"
        ws.mkdir()
        a, b = guarded.TaskState(self.d / "state.json"), []
        go = lambda st, p, fn: guarded.run_plan(p, root=ws, policy=guarded.Policy(), state=st, exec_fn=fn)
        go(a, plan, lambda c, t: (b.append(guarded.TaskState(self.d / "state.json")), (1, "", "no"))[1])  # B starts while the step runs
        go(b[0], other, lambda c, t: (0, "", ""))
        (ws / "fixed").write_text("x")
        self.assertEqual(go(a, plan, lambda c, t: (0, "", ""))["status"], "completed")

    def test_a_malformed_state_refuses_instead_of_crashing(self):
        for bad in ({"write_failed": [1]}, {"pure_cache": {"k": "x"}}, {"pure_cache": {"k": {"rc": 0, "out": 5}}}, {"evidence_seen": {"k": "x"}}, {"steps_total": -5}, {"write_done": [{}]}):
            (self.d / "s.json").write_text(json.dumps(bad), encoding="utf-8")
            res = guarded.run_plan({"steps": [{"id": "a", "cmd": "x", "effect": "write"}]}, root=self.d, policy=guarded.Policy(), state=guarded.TaskState(self.d / "s.json"),
                                   exec_fn=lambda *a: self.fail("it ran"))
            self.assertEqual(res["status"], "rejected", bad)

    def test_a_busy_state_refuses_the_plan(self):
        state = guarded.TaskState(self.d / "s.json")
        real = ledgerio.file_lock
        with real(state.path):
            with mock.patch.object(ledgerio, "file_lock", lambda p, t=0: real(p, 0.1)):
                res = guarded.run_plan({"steps": [{"id": "a", "cmd": "x"}]}, root=self.d, policy=guarded.Policy(), state=state, exec_fn=lambda *a: self.fail("it ran"))
        self.assertEqual(res["status"], "rejected")

    def test_observing_a_huge_file_does_not_load_it_whole(self):
        with open(self.d / "big", "wb") as f:
            f.truncate(30_000_000)
        state = guarded.TaskState()
        with mock.patch.object(pathlib.Path, "read_bytes", side_effect=AssertionError("whole file read")):
            state.observe(self.d, "big")
        import hashlib
        self.assertEqual(state.d["observed"]["big"], hashlib.sha256(b"\0" * 30_000_000).hexdigest())


class FileTool(unittest.TestCase):
    def test_secret_files_and_their_copies_are_denied(self):
        for name in (".envrc", ".env", ".env.local", "prod.env", "prod.env.bak", "id_rsa", "id_rsa.bak", "id_rsa~", "id_ed25519.old", "id_ecdsa_sk", "server.pem.bak", "key.pem~",
                     "credentials", "credentials.json.bak", "credentials-prod.json", "auth.json~", "auth.json.bak", ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials",
                     "secrets.json", "client_secret.json", "secrets-prod.yaml"):
            for path in (name, "a/" + name, "a\\" + name.upper()):
                self.assertTrue(router.DENY_PATH.search(path), path)

    def test_a_long_name_is_judged_at_once(self):
        t0 = time.monotonic()
        for stem in ("credentials", "secrets", "client_secret", "id_rsa", ".env"):
            for fill in ("-", "_a", ".1", "~", ".bak"):
                router.DENY_PATH.search(stem + fill * 2000 + "!")
        self.assertLess(time.monotonic() - t0, 5)

    def test_a_reservation_covers_a_prompt_written_to_the_cache(self):
        ag = object.__new__(router.Agent)
        ag.provider, ag.acct = "openai", {}
        ag.price = {"in": 1.0, "cached": 0.1, "out": 0.0}
        self.assertGreaterEqual(ag.worst_usd(100_000, 0), ag.usd(100_000, 0, 0, write=100_000))

    def test_ordinary_files_stay_readable(self):
        for path in ("credentials.py", "tests/test_credentials.py", "credentials_test.py", "secrets.py", "docs/secrets.md", "environment.py", "id_rsa.pub", "author.json", "key.py", "keys.txt",
                     "src/envelope.py", "monkey"):
            self.assertFalse(router.DENY_PATH.search(path), path)


class HostileEvidence(Temp):
    def test_no_content_of_an_evidence_file_crashes_a_profile(self):
        for text in ("[]", "5", "[1, 2]", "null", DEEP, HUGE):
            (self.d / "f.json").write_text(text, encoding="utf-8")
            for name in profiles.REGISTRY:
                args = {k: "f.json" for k in ("file", "claims", "report", "data", "runs_json", "manifest", "path", "expected", "actual", "source")}
                got = profiles.run(self.d, {"profile": name, "args": {**args, "command": "exit 1", "sha": "a" * 40}})
                self.assertNotEqual(got["status"], "pass", (name, text[:10]))


class TaskFiles(Temp):
    def test_a_reader_never_sees_an_empty_or_partial_task_file(self):
        p, stop, wrong = self.d / "task.json", threading.Event(), []
        cli.write_json(p, {"n": 0, "pad": "x" * 200_000})

        def read():
            while not stop.is_set():
                try:
                    if len(cli.read_json(p)["pad"]) != 200_000:
                        wrong.append("short")
                except (SystemExit, ValueError, OSError) as exc:
                    wrong.append(repr(exc)[:200])
        ts = [threading.Thread(target=read) for _ in range(2)]
        [t.start() for t in ts]
        try:
            for n in range(150):
                cli.write_json(p, {"n": n, "pad": "x" * 200_000})
        finally:
            stop.set()
            [t.join() for t in ts]
        self.assertEqual(wrong, [])
        self.assertEqual([x.name for x in self.d.iterdir()], ["task.json"])

    def test_a_file_another_program_holds_open_can_still_be_written(self):
        p, src = self.d / "a.json", self.d / "src.json"
        src.write_text('{"n": 3}', encoding="utf-8")
        cli.write_json(p, {"n": 1})
        with open(p, encoding="utf-8"):
            cli.write_json(p, {"n": 2})
            self.assertEqual(cli.read_json(p), {"n": 2})
            cli.mirror_file(src, p)
        self.assertEqual(cli.read_json(p), {"n": 3})
        self.assertEqual(sorted(x.name for x in self.d.iterdir()), ["a.json", "src.json"])

    @unittest.skipIf(os.name == "nt", "POSIX file modes and links")
    def test_mode_is_kept_and_a_planted_link_is_not_followed(self):
        real, link = self.d / "real.json", self.d / "link.json"
        real.write_text("{}", encoding="utf-8")
        real.chmod(0o600)
        cli.write_json(real, {"n": 1})
        self.assertEqual((cli.read_json(real), real.stat().st_mode & 0o777), ({"n": 1}, 0o600))
        for write in (lambda: cli.write_json(link, {"n": 2}), lambda: cli.mirror_file(self.d / "src.json", link)):
            (self.d / "src.json").write_text('{"n": 2}', encoding="utf-8")
            link.unlink(missing_ok=True)
            link.symlink_to(real)
            write()
            self.assertEqual((cli.read_json(real), cli.read_json(link), link.is_symlink()), ({"n": 1}, {"n": 2}, False))

    def test_a_read_only_source_leaves_no_temporary_file(self):
        src, dst = self.d / "src.json", self.d / "dst.json"
        src.write_text("{}", encoding="utf-8")
        src.chmod(0o444)
        try:
            for _ in range(2):
                try:
                    cli.mirror_file(src, dst)
                except PermissionError:  # Windows: the first copy is read-only and is not replaced
                    pass
            self.assertEqual(sorted(x.name for x in self.d.iterdir()), ["dst.json", "src.json"])
        finally:
            src.chmod(0o644)
            dst.chmod(0o644)

    @unittest.skipUnless(os.name == "nt", "only Windows ever writes in place")
    def test_a_file_caught_in_the_middle_of_a_write_is_read_again(self):
        p = self.d / "a.json"
        p.write_text('{"n"', encoding="utf-8")
        threading.Timer(0.1, lambda: p.write_text('{"n": 1}', encoding="utf-8")).start()
        self.assertEqual(cli.read_json(p), {"n": 1})
        p.write_text('{"n"', encoding="utf-8")
        with self.assertRaises(SystemExit):
            cli.read_json(p)

    def test_directories_in_place_of_contract_files_do_not_stall(self):
        for i in range(5, 12):
            (self.d / "contracts" / "t" / f"v{i}.json").mkdir(parents=True)
        t0 = time.monotonic()
        self.assertIsNone(verify.latest_contract(self.d, "t"))
        self.assertLess(time.monotonic() - t0, 2)


class Servers(Temp):
    def test_mcp_answers_an_unparseable_line_and_goes_on(self):
        ping = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"})
        done = subprocess.run([sys.executable, "-m", "taskrail.mcp_server"], input="\n".join([DEEP, HUGE, ping]) + "\n", capture_output=True, text=True, timeout=60,
                              env={**os.environ, "PYTHONPATH": str(REPO)}, cwd=self.d)
        answers = [json.loads(x) for x in done.stdout.splitlines()]
        self.assertEqual([a.get("error", {}).get("code") for a in answers], [-32700, -32700, None])
        self.assertEqual(answers[-1]["id"], 7)

    def test_a_meter_that_hangs_makes_the_lane_unavailable(self):
        with mock.patch.object(shutil, "which", return_value="m"), mock.patch.object(routing.subprocess, "run", side_effect=subprocess.TimeoutExpired("m", 60)):
            with self.assertRaises(OverflowError):
                routing.meter_remaining({"meter": {"cmd": ["m"]}, "cmd": ["m"]}, "lane", self.d)

    def test_accept_command_has_a_time_limit(self):
        a = mock.Mock(accept_cmd=f'"{sys.executable}" -c "import time; time.sleep(20)"'.replace("\\", "/"), root=str(self.d))
        t0 = time.monotonic()
        with mock.patch.object(router, "ACCEPT_TIMEOUT_S", 1), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(router._accept(a))
        self.assertLess(time.monotonic() - t0, 15)


class EarlierFixesThatHadNoTest(Temp):
    def test_a_task_id_with_a_trailing_newline_is_refused(self):
        self.assertTrue(verify.valid_task_id("task-1"))
        self.assertFalse(verify.valid_task_id("task-1\n"))
        self.assertIsNone(verify.TASK_ID_RE.match("task-1\n"))

    def test_the_task_file_of_a_cli_lane_is_removed_on_every_path(self):
        cfg = {"accounts": {"lane": {"kind": "cli", "cmd": ["w", "{task_file}"], "limit": "none"}}}
        made = []
        real = tempfile.NamedTemporaryFile

        def spy(*a, **k):
            f = real(*a, **{**k, "dir": str(self.d)})
            made.append(f.name)
            return f
        from taskrail import shell
        with mock.patch.object(routing.tempfile, "NamedTemporaryFile", spy), mock.patch.object(shutil, "which", return_value=sys.executable), \
                mock.patch.object(shell, "run_tree", side_effect=RuntimeError("worker launch failed")), mock.patch.dict(os.environ, {"TASKRAIL_ZEN": "off"}):
            with self.assertRaises(RuntimeError):
                routing.run_cli(cfg, "lane", "task text", self.d, self.d / "l.jsonl", "t", self.d)
            self.assertEqual(len(made), 1)
            with mock.patch.object(routing, "cap_check", side_effect=OverflowError("cap")), self.assertRaises(OverflowError):
                routing.run_cli(cfg, "lane", "task text", self.d, self.d / "l.jsonl", "t", self.d)
        self.assertEqual([p for p in made if os.path.exists(p)], [])

    def test_drift_detector_has_no_built_in_project_scope(self):
        v = mock.Mock(changed={"src/a.py": 1, "ledgerkit/b.py": 1}, run="r")
        self.assertEqual(interrupts.d_objective_drift(v), [])
        self.assertEqual(interrupts.d_objective_drift(v, ("src/",))[0].evidence, ["ledgerkit/b.py"])


if __name__ == "__main__":
    unittest.main()
