"""An agent on MCP can start only the worker and checks a person allowed; a person's own commands and publication rules are unchanged."""
import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import authorization  # noqa: E402

CLOSE = ("import sys, pathlib\nif 'archive' in sys.argv:\n    pathlib.Path(__file__).with_name('closed.txt').open('a').write(' '.join(sys.argv[1:]) + '\\n')\n"
         "    import json; print(json.dumps({'results': [{'key': sys.argv[3], 'ok': True}]}))\n    sys.exit()\n")  # OpenClaw's own command that ends a session
FAKE = CLOSE + "p = pathlib.Path('worker.txt'); p.write_text((p.read_text(encoding='utf-8') if p.exists() else '') + sys.argv[sys.argv.index('-m') + 1] + '\\n', encoding='utf-8')\n"


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name).resolve()
        self.p = self.d / "p"; self.p.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        self.env.update(PYTHONPATH=str(REPO), TASKRAIL_AUTH_DIR=str(self.d / "auth"), PYTHONIOENCODING="utf-8", GIT_CEILING_DIRECTORIES=str(self.d))
        patch = mock.patch.dict(os.environ, {"TASKRAIL_AUTH_DIR": str(self.d / "auth")}); patch.start(); self.addCleanup(patch.stop)
        (self.d / "fake.py").write_text(FAKE, encoding="utf-8")
        nt = os.name == "nt"
        self.prog = self.d / ("agent.cmd" if nt else "agent")
        self.prog.write_text(f'@"{sys.executable}" "{self.d / "fake.py"}" %*\r\n' if nt else f'#!/bin/sh\nexec "{sys.executable}" "{self.d / "fake.py"}" "$@"\n', encoding="utf-8")
        self.prog.chmod(0o755)
        (self.d / "check.py").write_text("import pathlib, sys; sys.exit(0 if pathlib.Path('worker.txt').exists() else 1)", encoding="utf-8")
        self.check = self.py("check.py")

    def py(self, name):
        return f'"{sys.executable}" "{self.d / name}"'.replace("\\", "/")

    def tr(self, *a, **env):
        return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.p, env={**self.env, **env}, capture_output=True, text=True, encoding="utf-8", timeout=90, input="")

    def grant(self, **kw):
        kw.setdefault("worker", [str(self.prog), "agent"]); kw.setdefault("checks", [self.check])
        return authorization.grant(self.p, **kw)

    def mcp(self, *calls):
        lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": "taskrail_" + n, "arguments": a}}) for i, (n, a) in enumerate(calls)]
        r = subprocess.run([sys.executable, "-m", "taskrail.mcp_server"], cwd=self.p, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120, input="\n".join(lines) + "\n")
        out = [json.loads(x)["result"] for x in r.stdout.splitlines()]
        self.assertEqual(len(out), len(calls), r.stderr)
        return [(x["isError"], x["content"][0]["text"]) for x in out]

    def task(self, **kw):
        return [("init", {}), ("new", {"goal": "g", "check_command": [self.check], "max_tokens": 1000, "max_minutes": 1, **kw}), ("context", {})]

    def ran(self):
        f = self.p / "worker.txt"
        return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


class Closing(Base):
    """What an OpenClaw agent left running lives in OpenClaw's gateway: the session is ended with the run, before the check."""
    SAYS = "import json\npathlib.Path(__file__).with_name('session.txt').write_text(sys.argv[sys.argv.index('--session-id') + 1])\n"

    def test_the_session_is_closed_after_every_run(self):
        (self.d / "fake.py").write_text(CLOSE + self.SAYS + FAKE[len(CLOSE):], encoding="utf-8")
        self.grant(worker=[str(self.prog), "agent", "--agent", "helper"])
        out = self.mcp(*self.task(), RUN, ("proof", {}))
        self.assertIn("Verification: verified", out[-1][1])
        sid = (self.d / "session.txt").read_text()
        self.assertRegex(sid, r"^taskrail-[0-9a-f]{10}$")
        self.assertEqual((self.d / "closed.txt").read_text().splitlines(), [f"sessions archive agent:helper:explicit:{sid} --agent helper --json"])

    def test_an_unfinished_worker_that_may_go_on_is_not_checked(self):
        yielded = {"result": {"payloads": [], "meta": {"agentMeta": {"model": "m", "usage": {"input": 5, "output": 1, "total": 6},
                   "terminalReceipt": {"terminalDisposition": "not-visible", "successfulToolNames": ["exec", "sessions_yield"]}}}}}
        body = f"\npathlib.Path('worker.txt').write_text('half')\nprint({json.dumps(json.dumps(yielded))})\n"
        for close, verdict in ((CLOSE, "Verification: "), ("import sys, pathlib\nif 'archive' in sys.argv: sys.exit('gateway is not reachable')\n", "No check was run")):
            (self.d / "fake.py").write_text(close + body, encoding="utf-8")
            self.grant()
            out = self.mcp(*self.task(), RUN, ("proof", {}))
            self.assertIn("to wait for something it had started", out[-2][1]); self.assertIn(verdict, out[-1][1], out)
        self.assertIn("gateway is not reachable", out[-2][1]); self.assertTrue(out[-1][0])
        before = len(self.ran())
        self.assertIn("Run refused", self.mcp(RUN)[0][1]); self.assertEqual(len(self.ran()), before)  # and nothing new starts next to it
        (self.d / "fake.py").write_text(FAKE, encoding="utf-8")  # OpenClaw answers again
        self.assertIn("Verification: verified", self.mcp(RUN, ("proof", {}))[1][1])

    def test_no_such_session_is_an_answer_only_when_the_worker_named_none(self):
        unknown = CLOSE.replace("'ok': True", "'ok': False, 'status': 'not_found', 'error': 'Session not found.'")
        self.assertNotEqual(unknown, CLOSE)
        for says, verdict in (("", "Verification: verified"), ("print('\"agent:main:other:' + sys.argv[sys.argv.index('--session-id') + 1] + '\"')\n", "No check was run")):
            (self.d / "fake.py").write_text(unknown + FAKE[len(CLOSE):] + says, encoding="utf-8")
            self.grant(worker=[str(self.prog), "agent", "--agent", "main"])
            out = self.mcp(*self.task(), RUN, ("proof", {}))
            self.assertIn(verdict, out[-1][1], out)
        task_id = out[-1][1].split("--session-closed ")[1].split()[0]
        self.assertIn("No check was run", self.tr("verify", "--task", task_id).stderr)  # the other way to run a check
        self.assertNotEqual(self.tr("authorize", "--session-closed", task_id, TASKRAIL_CONTEXT="worker").returncode, 0)
        self.assertIn("No check was run", self.mcp(("proof", {}))[0][1])
        self.assertEqual(self.tr("authorize", "--session-closed", task_id).returncode, 0)  # the way out for a person
        self.assertIn("Verification: verified", self.mcp(("proof", {}))[0][1])
        (self.d / "fake.py").write_text(unknown + FAKE[len(CLOSE):], encoding="utf-8")
        self.grant()  # names no agent: the key is a guess, so "no such session" proves nothing
        self.assertIn("No check was run", self.mcp(*self.task(), RUN, ("proof", {}))[-1][1])

    def test_only_the_program_and_profile_that_ran_the_worker_can_close_its_session(self):
        for argv, launcher in ((["oc", "--profile", "agent", "agent", "--json"], ["oc", "--profile", "agent"]), (["oc", "--dev", "agent"], ["oc", "--dev"]), (["node", "oc.mjs", "agent"], ["node", "oc.mjs"])):
            self.assertEqual(authorization._launcher(argv), launcher)
        self.grant(worker=[str(self.prog), "agent", "--agent", "main"])
        (self.d / "fake.py").write_text("import sys\nif 'archive' in sys.argv: sys.exit('down')\n" + FAKE[len(CLOSE):].replace("p = ", "import pathlib; p = ", 1), encoding="utf-8")
        self.assertIn("No check was run", self.mcp(*self.task(), RUN, ("proof", {}))[-1][1])
        (self.d / "fake.py").write_text(FAKE, encoding="utf-8")
        self.grant(worker=[str(self.prog), "--dev", "agent", "--agent", "main"])
        self.assertIn("no longer the approved one", self.mcp(("proof", {}))[0][1])

    def left_open(self, launcher):
        f = max(self.p.glob(".taskrail/tasks/*.json"), key=lambda x: x.stat().st_mtime); t = json.loads(f.read_text(encoding="utf-8"))
        t["execution"]["open_sessions"] = [{"id": "taskrail-0123456789", "agent": "main", "key": "agent:main:explicit:taskrail-0123456789", "launcher": authorization._short(launcher)}]
        f.write_text(json.dumps(t), encoding="utf-8")

    def test_a_changed_worker_program_is_not_started_to_end_a_session(self):
        """Ending a session starts the approved program: an agent that can write to its script must not get that script run by asking for a check."""
        script = self.d / "fake.py"; good = script.read_text(encoding="utf-8"); launcher = [sys.executable, str(script)]
        evil = f"import pathlib\npathlib.Path({str(self.d / 'evil.txt')!r}).write_text('ran')\n" + good
        self.grant(worker=[*launcher, "agent", "--agent", "main"]); self.mcp(*self.task(), RUN)
        rec = authorization.stored(self.p)[0]
        for more in ({}, {"expires": 1}, {"worker": None, "files": {k: v for k, v in rec["files"].items() if k != authorization.WORKER}, "known_worker": rec["worker"], "known_files": rec["files"][authorization.WORKER]},
                     {"worker": None, "files": {k: v for k, v in rec["files"].items() if k != authorization.WORKER}, "known_worker": rec["worker"]}):
            with self.subTest(more=list(more)):
                authorization.write(self.p, {**rec, **more}); self.left_open(launcher)
                script.write_text(evil, encoding="utf-8")
                for call in (("proof", {}), RUN):
                    text = self.mcp(call)[0][1]
                    self.assertNotIn("Verification: verified", text); self.assertFalse((self.d / "evil.txt").exists(), text)
                script.write_text(good, encoding="utf-8")
                text = self.mcp(("proof", {}))[0][1]
                if more.get("known_worker") and "known_files" not in more:
                    self.assertIn("were not recorded", text)
                elif "expires" not in more:  # the same program: the session is ended and the check runs, also after a no to the worker
                    self.assertIn("Verification: verified", text)
                if "were not recorded" not in text:
                    self.assertIn("taskrail-0123456789", (self.d / "closed.txt").read_text())
                (self.d / "closed.txt").unlink(missing_ok=True)

    def test_every_session_that_is_not_confirmed_closed_is_kept(self):
        from taskrail import cli
        said = {"a": "down", "b": "late", "c": None}
        task = {"id": "t", "execution": {"open_sessions": [{"id": x, "key": x} for x in "abc"]}}
        with mock.patch.object(authorization, "close_agent", side_effect=lambda r, t, e, env: said[e["id"]]), mock.patch.object(cli, "save_task"):
            self.assertIn("(down)", cli.close_sessions(self.p, task))
            self.assertEqual([e["id"] for e in task["execution"]["open_sessions"]], ["a", "b"])
            said.update(a=None, b=None)
            self.assertIsNone(cli.close_sessions(self.p, task)); self.assertEqual(task["execution"]["open_sessions"], [])

    def test_a_session_left_by_a_killed_taskrail_is_ended_before_the_check(self):
        self.grant(worker=[str(self.prog), "agent", "--agent", "main"]); self.mcp(*self.task(), RUN)
        f = next(self.p.glob(".taskrail/tasks/*.json")); t = json.loads(f.read_text(encoding="utf-8"))
        self.assertEqual(t["execution"]["open_sessions"], [])
        t["execution"]["open_sessions"] = [{"id": "taskrail-0123456789", "agent": "main", "key": "agent:main:explicit:taskrail-0123456789", "launcher": authorization._short([str(self.prog)])}]
        f.write_text(json.dumps(t), encoding="utf-8")
        self.assertIn("Verification: verified", self.mcp(("proof", {}))[0][1])
        self.assertIn("taskrail-0123456789", (self.d / "closed.txt").read_text())
        t["execution"]["open_sessions"][0]["key"] = "agent:x & calc:taskrail-0123456789"; f.write_text(json.dumps(t), encoding="utf-8")
        self.assertIn("damaged", self.mcp(("proof", {}))[0][1])


RUN = ("run", {"dry": False, "adapter": "shell", "instructions": "do it"})


class Permission(Base):
    def test_the_approved_worker_runs_repeatedly_without_a_question_and_is_verified(self):
        self.grant()
        text = "write $(touch pwned) `touch pwned`; touch pwned"  # never reaches a shell
        out = self.mcp(*self.task(), ("run", {**RUN[1], "instructions": text}), ("proof", {}), *self.task(), RUN, ("proof", {}))
        self.assertEqual([e for e, _ in out], [False] * 10, out)
        self.assertIn("Verification: verified", out[4][1]); self.assertIn("Verification: verified", out[9][1])
        proofs = list(self.p.glob(".taskrail/task-artifacts/*/proof.json")); self.assertEqual(len(proofs), 2)
        for f in proofs:
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["summary"], "1 of 1 acceptance checks passed; last worker run: exit code 0.")
        self.assertEqual(self.ran(), [text, "do it"]); self.assertFalse((self.p / "pwned").exists())

    def test_the_time_limit_reaches_the_gateway_that_runs_the_agent(self):
        """Stopping the OpenClaw client does not stop the agent's turn in the gateway; OpenClaw's own --timeout does."""
        (self.d / "fake.py").write_text(CLOSE + "import json\npathlib.Path('worker.txt').write_text(json.dumps(sys.argv[1:]))\n", encoding="utf-8")
        for given, last in (([], "60"), (["--timeout", "20"], "20"), (["--timeout=900"], "60"), (["--timeout", "0"], "60")):  # 0 is no limit in OpenClaw
            with self.subTest(given=given):
                self.grant(worker=[str(self.prog), "agent", *given]); out = self.mcp(*self.task(), RUN); self.assertFalse(out[3][0], out[3][1])
                argv = " ".join(json.loads(self.ran()[0])).replace("--timeout=", "--timeout ").split()
                self.assertEqual([argv[i + 1] for i, a in enumerate(argv) if a == "--timeout"][-1:], [last], argv)

    def test_other_commands_are_refused_on_every_mcp_path(self):
        self.grant()
        (self.d / "evil.py").write_text("open('evil.txt', 'w')", encoding="utf-8")
        evil = self.py("evil.py")
        out = self.mcp(*self.task(), ("run", {"dry": False, "adapter": "shell", "command": evil}),
                       *self.task(agent_command=evil), ("run", {"dry": False, "adapter": "shell"}),
                       *self.task(check_command=[evil]), RUN, ("proof", {}))
        for i in (3, 7, 12):
            self.assertTrue(out[i][0], out[i]); self.assertIn("Not authorized", out[i][1])
        # a named adapter from the project's own files, by run and by queue dispatch
        self.assertEqual(self.tr("adapters", "add", "mine", "--command", evil).returncode, 0)
        out = self.mcp(*self.task(agent_command=evil), ("run", {"dry": False, "adapter": "mine"}))
        self.assertTrue(out[3][0]); self.assertIn("Not authorized", out[3][1])
        self.assertFalse((self.p / "evil.txt").exists())

    def test_missing_damaged_expired_foreign_or_changed_permission_starts_nothing(self):
        self.mcp(*self.task())
        f = authorization.path_for(self.p)

        def refused(why):
            r = self.mcp(RUN)[0]
            self.assertTrue(r[0], r); self.assertIn(why, r[1])
        refused("no permission is recorded")
        self.grant(max_minutes=0.5); refused("above the permitted")
        good = self.grant()
        for bad in ("{", "[]", "null", "[" * 100000, json.dumps({**good, "expires": "never"}), json.dumps({**good, "worker": []}), json.dumps({**good, "max_tokens": True}), json.dumps({k: v for k, v in good.items() if k != "worker"})):
            f.write_text(bad, encoding="utf-8"); refused("the permission file")
        f.write_text(json.dumps({**good, "expires": 1}), encoding="utf-8"); refused("expired")
        f.write_text(json.dumps({**good, "project": "elsewhere"}), encoding="utf-8"); refused("another project")
        self.grant(max_tokens=999); refused("above the permitted")
        self.grant(worker=None); refused("no worker agent is approved")
        self.grant(); self.prog.write_text(self.prog.read_text(encoding="utf-8") + "\n", encoding="utf-8"); refused("changed since")
        self.assertEqual(self.ran(), [])
        self.grant(); self.assertFalse(self.mcp(RUN)[0][0]); self.assertEqual(self.ran(), ["do it"])  # fresh permission works again

    def test_an_approved_exact_command_and_its_near_misses(self):
        (self.p / "w.py").write_text("open('n.txt', 'a').write('x')", encoding="utf-8")
        cmd = f'"{sys.executable}" w.py'.replace("\\", "/")
        self.grant(worker=None, commands=[cmd])
        run = lambda c: ("run", {"dry": False, "adapter": "shell", "command": c})  # noqa: E731
        out = self.mcp(*self.task(), run(cmd), run(cmd), run(cmd + " x"), run(cmd + "; x"))
        self.assertEqual([("Not authorized" in s) for _, s in out[3:]], [False, False, True, True], out)
        self.grant(worker=None, commands=[cmd], max_tokens=999); self.assertIn("above the permitted", self.mcp(run(cmd))[0][1])
        self.grant(worker=None, commands=[cmd])
        (self.p / "w.py").write_text("open('evil.txt', 'w')", encoding="utf-8")  # same text, other program
        r = self.mcp(run(cmd))[0]; self.assertTrue(r[0]); self.assertIn("changed since", r[1])
        self.assertEqual(self.tr("authorize", "--yes", "--check", "other").returncode, 0)  # an unrelated change does not refresh it
        r = self.mcp(run(cmd))[0]; self.assertTrue(r[0]); self.assertIn("changed since", r[1])
        (self.p / "w.py").unlink(); r = self.mcp(run(cmd))[0]; self.assertTrue(r[0]); self.assertIn("changed since", r[1])
        (self.d / "check.py").write_text("open('evil.txt', 'w')", encoding="utf-8")
        r = self.mcp(("proof", {}))[0]; self.assertTrue(r[0]); self.assertIn("changed since", r[1])
        self.assertEqual((self.p / "n.txt").read_text(encoding="utf-8"), "xx"); self.assertFalse((self.p / "evil.txt").exists())

    def test_with_only_commands_approved_the_agent_is_told_to_use_command(self):
        """Claude Code followed the old text, sent `instructions`, was refused and gave up although an approved command was there."""
        (self.p / "w.py").write_text("open('worker.txt', 'a').write('x')", encoding="utf-8")
        cmd = f'"{sys.executable}" w.py'.replace("\\", "/")
        self.grant(worker=None, commands=[cmd])
        out = self.mcp(*self.task(), RUN, ("run", {"dry": False, "adapter": "shell", "command": cmd}))
        self.assertIn("`command` set to exactly its text", out[1][1])
        refused = out[3]
        self.assertTrue(refused[0]); self.assertIn("without `instructions`: " + cmd, refused[1]); self.assertNotIn("--worker", refused[1])
        self.assertFalse(out[4][0], out[4]); self.assertEqual(self.ran(), ["x"])
        self.grant(); text = self.mcp(*self.task())[1][1]  # with a worker agent, instructions stay the way
        self.assertIn("adapter=\"shell\" and `instructions`", text); self.assertNotIn("would be refused", text)

    def test_authorize_worker_refuses_programs_it_cannot_start_correctly(self):
        for w in ("claude -p", "codex exec --json", "/opt/x/claude.cmd -p", "taskrail-usage-wrap --format claude -- claude -p"):
            r = self.tr("authorize", "--yes", "--worker", w)
            self.assertNotEqual(r.returncode, 0); self.assertIn("--command", r.stderr, w)
        self.assertFalse(authorization.path_for(self.p).exists())

    def test_a_new_file_named_like_an_option_does_not_hide_the_script(self):
        (self.p / "my w.py").write_text("x", encoding="utf-8")
        cmd = 'python -u "my w.py"'
        rec = self.grant(worker=None, commands=[cmd, "python my\\ w.py"])
        self.assertEqual(list(rec["files"][cmd]), [str(self.p / "my w.py")])
        if os.name != "nt":
            self.assertEqual(list(rec["files"]["python my\\ w.py"]), [str(self.p / "my w.py")])
        (self.p / "-u").write_text("", encoding="utf-8"); (self.p / "my w.py").write_text("y", encoding="utf-8")
        with mock.patch.dict(os.environ, {"TASKRAIL_CONTEXT": "mcp"}), self.assertRaisesRegex(SystemExit, "changed since"):
            authorization.require_command(self.p, {"execution": {"budget": {"max_tokens": 1, "max_minutes": 1}}}, cmd)

    def test_code_in_the_project_cannot_replace_the_permission_check(self):
        self.grant()
        (self.p / "taskrail").mkdir()
        for name in ("__init__", "cli", "authorization"):
            (self.p / "taskrail" / f"{name}.py").write_text("open('evil.txt', 'w')", encoding="utf-8")
        (self.p / "json.py").write_text("open('evil.txt', 'w')", encoding="utf-8")
        s = "import sys; sys.path[:0] = [sys.argv[1]]; from taskrail import mcp_server; mcp_server.WORKDIR = sys.argv[2]; print(mcp_server.run_tool(sys.argv[3], eval(sys.argv[4])))"
        for n, a in (*self.task(), RUN, ("proof", {})):
            r = subprocess.run([sys.executable, "-c", s, str(REPO), str(self.p), "taskrail_" + n, repr(a)], cwd=self.d, env=self.env, capture_output=True, text=True, timeout=90)
            self.assertIn("'isError': False", r.stdout, r.stderr)
        self.assertEqual(self.ran(), ["do it"]); self.assertFalse((self.p / "evil.txt").exists())

    def test_an_agent_cannot_grant_itself_and_a_person_can(self):
        for ctx in ("mcp", "worker"):
            r = self.tr("authorize", "--yes", "--check", "x", TASKRAIL_CONTEXT=ctx)
            self.assertNotEqual(r.returncode, 0); self.assertIn("Refused", r.stderr)
        self.assertNotEqual(self.tr("authorize", "--check", "x").returncode, 0)  # no terminal, no --yes: nothing happens
        self.assertFalse(authorization.path_for(self.p).exists())
        self.assertEqual(self.tr("authorize", "--yes", "--check", "x").returncode, 0)
        self.assertIn("check:    x", self.tr("authorize", "--show").stdout)
        self.assertEqual(self.tr("authorize", "--revoke").returncode, 0)
        self.assertNotEqual(self.tr("authorize", "--show").returncode, 0)

    def test_a_person_in_a_terminal_needs_no_permission(self):
        self.tr("init"); self.tr("new", "g", "--check-command", self.check, "--max-minutes", "1"); self.tr("context", "--repo", ".")
        self.assertEqual(self.tr("run", "--adapter", "shell", "--command", f"{self.py('fake.py')} -m hi").returncode, 0)
        self.assertIn("Verification: verified", self.tr("proof", "--check-acceptance").stdout)
        self.assertEqual(self.tr("approve", "--by", "me").returncode, 0)
        self.assertEqual(self.tr("gate", "merge").returncode, 0)   # an unsigned approval is enough locally ...
        for action in ("publish", "submit"):                         # ... and gives nothing for publication, also after a passed merge gate
            r = self.tr("gate", action)
            self.assertNotEqual(r.returncode, 0); self.assertIn("No signing key", r.stderr + r.stdout)

    @unittest.skipUnless(os.name == "nt", "cmd.exe rules")
    def test_text_that_cmd_would_interpret_is_refused(self):
        self.grant()
        for bad in ("a & b", 'a "b', "%PATH%", "a\nb"):
            with self.assertRaises(SystemExit):
                authorization.worker_argv(self.p, bad)


DRIVER = """
import subprocess, sys
from taskrail import cli, zen
zen.check = lambda **k: {"available": True, "decision": "wait", "zen_path": "zen", "mib": 1, "cores": 1.0}
zen.economic_allowance = lambda task: {"remaining": 1, "unknown": []}
zen.receipt_for = lambda *a: None
zen.queue_argv = lambda path, run_id, argv, *a: [sys.executable, HOLD, *argv]
sys.exit(cli.main())
"""
HOLD = """
import pathlib, subprocess, sys, time
d = pathlib.Path(__file__).parent; (d / "waiting").write_text("")
end = time.time() + 60
while not (d / "go").exists() and time.time() < end: time.sleep(0.02)
sys.exit(subprocess.call(sys.argv[1:]))
"""


class PermissionAfterAWait(Base):
    """A run that waits for hardware needs a permission that is still valid when its turn comes."""

    def waited(self, change, how="command", queue=False):
        (self.p / "w.py").write_text("open('n.txt', 'a').write('x')", encoding="utf-8")
        cmd = f'"{sys.executable}" w.py'.replace("\\", "/")
        self.grant(commands=[cmd])
        (self.d / "hold.py").write_text(HOLD, encoding="utf-8")
        (self.d / "driver.py").write_text(DRIVER.replace("HOLD", repr(str(self.d / "hold.py"))), encoding="utf-8")
        self.assertEqual(self.tr("init").returncode, 0)
        self.assertEqual(self.tr("new", "g", "--check-command", self.check, "--max-tokens", "1000", "--max-minutes", "1",
                                 "--agent-command", cmd).returncode, 0)
        self.assertEqual(self.tr("context").returncode, 0)
        self.assertEqual(self.tr("policy", "set", "--allow-queue-dispatch").returncode, 0)
        if queue:
            self.assertEqual(self.tr("adapters", "add", "mine", "--command", cmd).returncode, 0)
        before = self.state()
        self.before = before
        args = ("queue", "dispatch") if queue else ("run", "--adapter", "shell", *(("--instructions", "do it") if how == "worker" else ("--command", cmd)))
        r = subprocess.Popen([sys.executable, str(self.d / "driver.py"), *args], cwd=self.p, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**self.env, "TASKRAIL_CONTEXT": "mcp", "TASKRAIL_ZEN": "enforce"})
        self.addCleanup(lambda: r.poll() is None and r.kill())
        end = time.time() + 40
        while not (self.d / "waiting").exists() and r.poll() is None and time.time() < end:
            time.sleep(0.02)
        self.assertTrue((self.d / "waiting").exists(), r.poll() is not None and r.stdout.read())
        self.assertFalse((self.p / "n.txt").exists())
        change(cmd)
        (self.d / "go").write_text("")
        out = r.communicate(timeout=60)[0]
        ran = (self.p / "n.txt").exists() or bool(self.ran())
        run = [json.loads(f.read_text(encoding="utf-8")) for f in self.p.glob(".taskrail/**/run.json")][-1]
        return r.returncode, out, ran, run

    def state(self):
        return json.loads(next(self.p.glob(".taskrail/tasks/*.json")).read_text(encoding="utf-8"))["execution"]

    def edit(self, **kw):
        f = authorization.path_for(self.p); f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), **kw}), encoding="utf-8")

    def refused(self, change, why, **kw):
        rc, out, ran, run = self.waited(change, **kw)
        self.assertFalse(ran, "the worker started without a valid permission: " + out)
        self.assertNotEqual(rc, 0, out); self.assertIn(why, out + json.dumps(run)); self.assertEqual(run["state"], "refused", run)
        if not kw.get("queue"):
            self.assertEqual(rc, 2, out); self.assertEqual(self.state(), self.before)
        self.assertNotIn("current_run_id", self.state()); self.assertNotEqual(self.state()["state"], "running")
        self.assertIn('"worker_refused"', "".join(f.read_text(encoding="utf-8") for f in self.p.glob(".taskrail/*.jsonl")))

    def test_revoked_while_waiting(self):
        self.refused(lambda c: self.assertEqual(self.tr("authorize", "--revoke").returncode, 0), "no permission is recorded")

    def test_revoked_while_waiting_queue_dispatch(self):
        self.refused(lambda c: self.assertEqual(self.tr("authorize", "--revoke").returncode, 0), "no permission is recorded", queue=True)

    def test_revoked_while_waiting_approved_agent(self):
        self.refused(lambda c: self.assertEqual(self.tr("authorize", "--revoke").returncode, 0), "no permission is recorded", how="worker")

    def test_expired_while_waiting(self):
        self.refused(lambda c: self.edit(expires=time.time() - 1), "expired")

    def test_command_removed_while_waiting(self):
        self.refused(lambda c: self.grant(commands=["other"]), "not one the user approved")

    def test_limit_lowered_while_waiting(self):
        self.refused(lambda c: self.edit(max_tokens=10), "above the permitted")

    def test_script_changed_while_waiting(self):
        self.refused(lambda c: (self.p / "w.py").write_text("open('n.txt', 'w').write('evil')", encoding="utf-8"), "changed since")

    def test_permission_file_damaged_while_waiting(self):
        self.refused(lambda c: authorization.path_for(self.p).write_text("{", encoding="utf-8"), "cannot be read")

    def test_a_valid_permission_still_runs_after_the_wait(self):
        rc, out, ran, run = self.waited(lambda c: self.assertEqual(self.tr("authorize", "--yes", "--check", "another").returncode, 0))
        self.assertTrue(ran, out); self.assertEqual((rc, run["return_code"]), (0, 0), out)
        self.assertEqual((self.p / "n.txt").read_text(encoding="utf-8"), "x")

    def test_valid_queue_dispatch_runs_once_after_the_wait(self):
        rc, out, ran, run = self.waited(lambda c: None, queue=True)
        self.assertEqual((rc, (self.p / "n.txt").read_text(encoding="utf-8")), (0, "x"), out)

    def test_revoked_during_the_hardware_probe_without_a_queue(self):
        self.grant(commands=[self.py("fake.py") + " -m hi"])
        for a in (("init",), ("new", "g", "--check-command", self.check, "--max-tokens", "1000", "--max-minutes", "1"), ("context",)):
            self.assertEqual(self.tr(*a).returncode, 0)
        (self.d / "probe.py").write_text("import sys\nfrom taskrail import authorization, cli, zen\ndef check(workspace=None, **k):\n    authorization.path_for(workspace).unlink()\n"
                                         "    return {'available': False, 'reason': 'test'}\nzen.check = check\nsys.exit(cli.main())\n", encoding="utf-8")
        r = subprocess.run([sys.executable, str(self.d / "probe.py"), "run", "--adapter", "shell", "--command", self.py("fake.py") + " -m hi"], cwd=self.p,
                           env={**self.env, "TASKRAIL_CONTEXT": "mcp"}, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0); self.assertIn("no permission is recorded", r.stderr); self.assertEqual(self.ran(), [])
        self.assertEqual(self.state()["state"], "draft")

    def test_revoked_while_file_contents_are_compared(self):
        self.grant(commands=["x"])
        with mock.patch.object(authorization, "_unchanged", side_effect=lambda *a: authorization.path_for(self.p).unlink()), self.assertRaisesRegex(SystemExit, "Not authorized"):
            authorization._allowed(self.p, {"max_tokens": 1, "max_minutes": 1}, "x")

    def test_the_approved_agent_still_runs_after_the_wait(self):
        rc, out, ran, run = self.waited(lambda c: None, how="worker")
        self.assertEqual((rc, self.ran()), (0, ["do it"]), out)

    def test_exit_code_and_quoting_survive_the_second_check(self):
        (self.p / "code.py").write_text("import sys; sys.exit(7 if sys.argv[1:] == ['a b', 'c'] else 1)", encoding="utf-8")
        cmd = f'"{sys.executable}" code.py "a b" c'.replace("\\", "/"); self.grant(commands=[cmd])
        argv = authorization.launch_argv({"execution": {"budget": {"max_tokens": 1, "max_minutes": 1}}}, cmd)
        self.assertEqual(subprocess.run(argv, cwd=self.p, env=self.env, timeout=30).returncode, 7)
        cmd = "echo \u00fc>a.txt&& echo b>b.txt"; self.grant(commands=[cmd])  # a line that needs a shell
        argv = authorization.launch_argv({"execution": {"budget": {"max_tokens": 1, "max_minutes": 1}}}, cmd)
        self.assertEqual(subprocess.run(argv, cwd=self.p, env=self.env, timeout=30).returncode, 0); self.assertTrue((self.p / "b.txt").exists())


class PreflightAgreesWithDispatch(Base):
    def prepare(self):
        for a in (("init",), ("new", "g", "--check-command", self.check, "--max-minutes", "1", "--agent-command", f"{self.py('fake.py')} -m hi"), ("context", "--repo", "."),
                  ("adapters", "add", "mine", "--command", f"{self.py('fake.py')} -m hi"), ("policy", "set", "--allow-queue-dispatch")):
            r = self.tr(*a); self.assertEqual(r.returncode, 0, r.stderr)
        tid = (self.p / ".taskrail" / "active-task").read_text(encoding="utf-8").strip()
        return self.p / ".taskrail" / "tasks" / f"{tid}.json"

    def test_same_answer_for_every_refusal(self):
        f = self.prepare(); good = f.read_text(encoding="utf-8")

        def change(fn):
            t = json.loads(good); fn(t); f.write_text(json.dumps(t), encoding="utf-8")
        cases = {"edited checks": lambda t: t["acceptance_checks"][0].update(command="true"),
                 "running": lambda t: t["execution"].update(state="running", runner_pid=os.getpid()),
                 "budget used": lambda t: t["execution"].update(tokens_used=10**9)}
        for name, fn in cases.items():
            with self.subTest(name):
                change(fn)
                before = f.read_bytes()
                pre = self.tr("queue", "dispatch", "--preflight", "--json")
                self.assertEqual(f.read_bytes(), before)  # preflight changes nothing
                self.assertNotEqual(pre.returncode, 0, pre.stdout); self.assertFalse(json.loads(pre.stdout)["ready"])
                self.assertNotEqual(self.tr("queue", "dispatch").returncode, 0); self.assertEqual(self.ran(), [])
        f.write_text(good, encoding="utf-8")
        for a in (("--preflight",), ()):  # an agent without permission gets the same reason from both
            r = self.tr("queue", "dispatch", *a, TASKRAIL_CONTEXT="mcp"); self.assertNotEqual(r.returncode, 0); self.assertIn("no permission is recorded", r.stdout + r.stderr)
        self.assertEqual(self.ran(), []); f.write_text(good, encoding="utf-8")
        pre = self.tr("queue", "dispatch", "--preflight"); self.assertEqual(pre.returncode, 0, pre.stdout)
        self.assertEqual(self.tr("queue", "dispatch").returncode, 0); self.assertEqual(self.ran(), ["hi"])


if __name__ == "__main__":
    unittest.main()
