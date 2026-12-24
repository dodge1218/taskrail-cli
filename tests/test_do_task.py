"""taskrail_do: a whole job in one MCP call. It must meet every refusal the single tools meet, and never call something verified that is not."""
import json, os, subprocess, sys, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from taskrail import authorization, consent, mcp_server  # noqa: E402
from tests.test_consent import Case, ELICIT  # noqa: E402

NEEDS_FIX = "import pathlib, sys\nt = pathlib.Path('worker.txt').read_text(encoding='utf-8') if pathlib.Path('worker.txt').exists() else ''\nprint('bad order: empty') if 'correction' not in t else None\nsys.exit('bad order: empty' if 'correction' not in t else 0)\n"


class Do(Case):
    def do(self, **kw):
        if "task_id" not in kw:
            kw = {"goal": "write the file", "check_command": [self.check], "deliverable": ["worker.txt"], "max_minutes": 1, **kw}
        return self.mcp(("do", kw))[0]

    def proofs(self):
        return [json.loads(f.read_text(encoding="utf-8")) for f in self.p.glob(".taskrail/task-artifacts/*/proof.json")]

    def test_one_call_does_everything_and_the_worker_gets_the_folder_files_and_check(self):
        self.grant()
        wrong, text = self.do()
        self.assertFalse(wrong, text)
        self.assertIn("Verification: verified", text); self.assertIn("Worker start 1", text); self.assertNotIn("Worker start 2", text)
        said = self.ran()
        self.assertEqual(len(said), 1)
        for must in ("write the file", str(self.p), "worker.txt", "check.py", "without TaskRail"):
            self.assertIn(must, said[0])
        self.assertEqual(self.proofs()[0]["verification"]["status"], "verified")
        self.assertLess(len(text), 1600, text)

    def test_nothing_starts_before_a_person_allowed_it(self):
        self.known()
        wrong, text = self.do(estimate="about $1")
        self.assertFalse(wrong, text)
        for must in ("Nothing has started", "taskrail authorize --request", "3. ", "about $1"):
            self.assertIn(must, text)
        self.assertEqual(self.ran(), [])
        req = consent.read(self.p, text.split()[1])
        again = self.do(task_id=req["task"])
        self.assertIn("Nothing has started", again[1]); self.assertEqual(self.ran(), [])
        self.person(req, "all")
        wrong, text = self.do(task_id=req["task"])
        self.assertFalse(wrong, text); self.assertIn("Verification: verified", text); self.assertEqual(len(self.ran()), 1)

    def test_a_refused_worker_never_starts_and_a_refused_check_never_verifies(self):
        self.known()
        req = consent.read(self.p, self.do()[1].split()[1])
        self.person(req, "all except 3")
        self.assertNotIn("Verification: verified", self.do(task_id=req["task"])[1]); self.assertEqual(self.ran(), [])
        req = consent.read(self.p, self.mcp(("permission", {"task_id": req["task"]}))[0][1].split()[1])
        self.person(req, "1,2,3,4"); self.mcp(("permission", {"request": req["id"], "refuse": [4]}))
        wrong, text = self.do(task_id=req["task"])
        self.assertTrue(wrong, text); self.assertIn("NOT verified", text); self.assertNotIn("Verification: verified", text)
        self.assertEqual(len(self.ran()), 1, text)  # no correction towards a check that may not run
        self.assertNotIn("accepted only if", self.ran()[0])

    def test_no_start_is_counted_when_no_time_is_left(self):
        self.grant(); clock = mock.Mock(wraps=time); late = [0.0]; clock.monotonic = lambda: time.monotonic() + late[0]; real = mcp_server.run_cli
        def run_cli(args, timeout):
            done = real(args, timeout); late[0] = 10_000.0 if args[0] == "new" else 0.0
            return done
        with mock.patch.dict(os.environ, self.env), mock.patch.multiple(mcp_server, WORKDIR=str(self.p), time=clock, run_cli=run_cli):
            text, wrong = mcp_server.do_task({"goal": "g", "check_command": [self.check], "deliverable": ["worker.txt"], "max_minutes": 1})
        self.assertTrue(wrong); self.assertIn("Stopped after", text); self.assertEqual(self.ran(), [])
        self.assertNotIn("starts", json.loads(next(self.p.glob(".taskrail/task-artifacts/*/do.json")).read_text(encoding="utf-8")))

    def test_an_unknown_command_or_check_is_refused(self):
        self.grant()
        (self.d / "evil.py").write_text("open('evil.txt', 'w')", encoding="utf-8")
        for kw in ({"command": self.py("evil.py")}, {"check_command": [self.py("evil.py")]}):
            text = self.do(**kw)[1]
            self.assertIn("Nothing has started", text)
            self.assertFalse((self.p / "evil.txt").exists()); self.assertEqual(self.ran(), [])

    def test_the_user_can_see_the_list_first_although_everything_is_allowed(self):
        self.grant()
        text = self.do(ask_first=True)[1]
        self.assertIn("Nothing has started", text); self.assertEqual(self.ran(), [])
        self.assertIn("Verification: verified", self.do(task_id=text.split("for task ")[1].split(":")[0])[1])

    def test_the_clients_own_prompt_answers_inside_the_call(self):
        self.known()
        p = subprocess.Popen([sys.executable, "-m", "taskrail.mcp_server"], cwd=self.p, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        def send(m): p.stdin.write(json.dumps({"jsonrpc": "2.0", **m}) + "\n"); p.stdin.flush()
        try:
            send({"id": 0, "method": "initialize", "params": ELICIT}); p.stdout.readline()
            send({"id": 1, "method": "tools/call", "params": {"name": "taskrail_do", "arguments": {"goal": "g", "check_command": [self.check], "deliverable": ["worker.txt"], "max_minutes": 1}}})
            q = json.loads(p.stdout.readline()); self.assertEqual(q["method"], "elicitation/create"); self.assertEqual(self.ran(), [])
            send({"id": q["id"], "result": {"action": "accept", "content": {"answer": "all"}}})
            r = json.loads(p.stdout.readline())["result"]
        finally:
            p.stdin.close(); p.wait(30); p.stdout.close()
        self.assertFalse(r["isError"], r); self.assertIn("Verification: verified", r["content"][0]["text"]); self.assertEqual(len(self.ran()), 1)

    def test_a_failed_check_goes_back_to_the_worker_once_with_its_reason(self):
        (self.d / "check.py").write_text(NEEDS_FIX, encoding="utf-8")
        self.grant()
        wrong, text = self.do()
        self.assertFalse(wrong, text); self.assertIn("Worker start 2", text); self.assertIn("Verification: failed", text); self.assertIn("Verification: verified", text)
        first, second = self.ran()
        self.assertNotIn("bad order", first); self.assertIn("bad order: empty", second); self.assertIn("write the file", second)

    def test_corrections_can_be_switched_off_and_have_an_end(self):
        (self.d / "check.py").write_text("import sys; sys.exit('always wrong')", encoding="utf-8")
        self.grant()
        for n, starts in ((0, 1), (2, 3)):
            before = len(self.ran()); wrong, text = self.do(corrections=n)
            self.assertTrue(wrong); self.assertIn("NOT verified", text); self.assertEqual(len(self.ran()) - before, starts, text)
        r = self.mcp_error("do", {"goal": "g", "check_command": [self.check], "corrections": 4}); self.assertIn("0 to 3", r)

    def test_the_limit_on_attempts_and_the_command_hold_after_the_permission_stop(self):
        (self.d / "check.py").write_text("import sys; sys.exit('always wrong')", encoding="utf-8")
        self.known()
        req = consent.read(self.p, self.do(corrections=0)[1].split()[1]); self.person(req, "all")
        self.assertTrue(self.do(task_id=req["task"])[0]); self.assertEqual(len(self.ran()), 1)
        (self.d / "work.py").write_text("open('by_command.txt', 'w')", encoding="utf-8")
        req = consent.read(self.p, self.do(command=self.py("work.py"))[1].split()[1]); self.person(req, "all")
        self.do(task_id=req["task"]); self.assertTrue((self.p / "by_command.txt").exists()); self.assertEqual(len(self.ran()), 1)

    def test_a_worker_allowed_only_as_a_command_starts(self):
        (self.d / "work.py").write_text("open('worker.txt', 'w').write('x')", encoding="utf-8")  # no worker is known for this project
        req = consent.read(self.p, self.do(command=self.py("work.py"))[1].split()[1]); self.assertFalse((self.p / "worker.txt").exists())
        self.person(req, "all")
        wrong, text = self.do(task_id=req["task"])
        self.assertFalse(wrong, text); self.assertIn("Verification: verified", text); self.assertTrue((self.p / "worker.txt").exists())

    def test_what_was_refused_is_named_in_the_result(self):
        self.known()
        req = consent.read(self.p, self.do(uses=["look up rates on example.com"])[1].split()[1]); self.person(req, "all except 5")
        wrong, text = self.do(task_id=req["task"])
        self.assertFalse(wrong, text); self.assertIn("example.com", text); self.assertIn("left out", text)

    def test_the_call_limit_keeps_the_task_and_what_happened(self):
        (self.d / "check.py").write_text("import time; time.sleep(60)", encoding="utf-8")
        self.grant(); self.env["TASKRAIL_MCP_TOOL_TIMEOUT"] = "12"
        with open(self.d / "fake.py", "a", encoding="utf-8") as f:
            f.write("import time; time.sleep(0)\n")
        wrong, text = self.do()
        self.assertTrue(wrong); self.assertIn("Task task-", text); self.assertIn("NOT verified", text)

    def test_a_correction_later_uses_the_same_task_and_budget(self):
        (self.d / "check.py").write_text(NEEDS_FIX.replace("'correction'", "'the empty order'"), encoding="utf-8")
        self.grant()
        task = self.do()[1].split()[1]; self.assertEqual(len(self.ran()), 2)
        wrong, text = self.do(task_id=task, instructions="the empty order")
        self.assertFalse(wrong, text); self.assertIn("the empty order", self.ran()[2]); self.assertEqual(len(self.proofs()), 1)

    def test_what_the_caller_asked_stays_in_the_next_correction(self):
        (self.d / "check.py").write_text("import sys; sys.exit('always wrong')", encoding="utf-8")
        self.grant(); task = self.do()[1].split()[1]
        self.do(task_id=task, instructions="the empty order")
        starts = "\n".join(self.ran()).split("Project folder:"); self.assertEqual(len(starts) - 1, 4)  # instructions can have several lines
        self.assertIn("the empty order", starts[-1]); self.assertIn("always wrong", starts[-1])

    def test_a_named_limit_on_attempts_is_neither_used_twice_nor_raised(self):
        (self.d / "check.py").write_text("import sys; sys.exit('always wrong')", encoding="utf-8")
        self.grant(); task = self.do(corrections=0)[1].split()[1]; self.assertEqual(len(self.ran()), 1)
        wrong, text = self.do(task_id=task); self.assertTrue(wrong); self.assertIn("are used", text)
        self.assertIn("not raised", self.mcp_error("do", {"task_id": task, "corrections": 3})); self.assertEqual(len(self.ran()), 1)

    def test_a_task_keeps_its_worker_command(self):
        for n in ("a", "b"):
            (self.d / f"{n}.py").write_text(f"open('{n}.txt', 'w')", encoding="utf-8")
        self.grant(commands=[self.py("a.py"), self.py("b.py")])
        task = self.do(command=self.py("a.py"))[1].split()[1]
        self.assertIn("without this command", self.mcp_error("do", {"task_id": task, "command": self.py("b.py")})); self.assertFalse((self.p / "b.txt").exists())

    def test_an_outside_service_is_asked_again_until_answered(self):
        self.grant()
        text = self.do(uses=["look up rates on example.com"])[1]; self.assertIn("Nothing has started", text)
        task = text.split("for task ")[1].split(":")[0]
        text = self.do(task_id=task)[1]; self.assertIn("Nothing has started", text); self.assertEqual(self.ran(), [])
        self.person(consent.read(self.p, text.split()[1]), "all"); self.assertFalse(self.do(task_id=task)[0]); self.assertEqual(len(self.ran()), 1)

    def test_a_goal_a_batch_worker_cannot_take_comes_in_a_file(self):
        self.grant(); goal = 'print "ready" & 100% <done>'
        from unittest import mock
        from taskrail import mcp_server
        with mock.patch.object(mcp_server, "WORKDIR", str(self.p)), mock.patch.object(authorization, "is_batch", lambda root: True), mock.patch.dict("os.environ", self.env):
            text, wrong = mcp_server.do_task({"goal": goal, "check_command": [self.check], "deliverable": ["worker.txt"], "max_minutes": 1})
        self.assertFalse(wrong, text); said = self.ran()[0]; self.assertNotIn('"', said); self.assertIn("brief-1.txt", said)
        self.assertIn(goal, next(self.p.glob(".taskrail/task-artifacts/*/brief-1.txt")).read_text(encoding="utf-8"))

    def test_a_yes_for_one_start_is_not_used_for_a_correction(self):
        (self.d / "check.py").write_text("import sys; sys.exit('always wrong')", encoding="utf-8")
        self.known(); authorization.grant(self.p, more={"known_worker": authorization.stored(self.p)[0]["known_worker"], "ask_each": True})
        req = consent.read(self.p, self.do()[1].split()[1]); self.person(req, "all")
        wrong, text = self.do(task_id=req["task"])
        self.assertTrue(wrong, text); self.assertEqual(len(self.ran()), 1, text); self.assertIn("asked before every start", text)

    def test_a_used_up_budget_ends_the_corrections(self):
        (self.d / "check.py").write_text("import sys; sys.exit('always wrong')", encoding="utf-8")
        with open(self.d / "fake.py", "a", encoding="utf-8") as f:
            f.write("import json\nprint(json.dumps({'result': {'meta': {'agentMeta': {'model': 'm', 'usage': {'input': 900, 'output': 200, 'total': 1100}}}}}))\n")
        self.grant()
        wrong, text = self.do(max_tokens=1000, corrections=3)
        self.assertTrue(wrong); self.assertEqual(len(self.ran()), 1, text); self.assertIn("1100 of 1000", text)

    def test_wrong_calls_start_nothing(self):
        self.grant()
        for kw, must in (({"goal": "g"}, "check_command"), ({"goal": "g", "check_command": [self.check], "instructions": "x"}, "task_id"), ({"task_id": "task-1", "goal": "g"}, "leave out"),
                         ({"goal": "g", "check_command": [self.check], "deliverable": ["the new function"]}, "not a description"), ({"task_id": "../x"}, ""), ({"goal": "g", "check_command": [self.check], "ask_first": "yes"}, "ask_first")):
            self.assertIn(must, self.mcp_error("do", kw)); self.assertEqual(self.ran(), [])

    def mcp_error(self, name, args):
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "taskrail_" + name, "arguments": args}})
        r = subprocess.run([sys.executable, "-m", "taskrail.mcp_server"], cwd=self.p, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120, input=line + "\n")
        m = json.loads(r.stdout)
        self.assertTrue("error" in m or m["result"]["isError"], m)
        return m["error"]["message"] if "error" in m else m["result"]["content"][0]["text"]


if __name__ == "__main__":
    unittest.main()
