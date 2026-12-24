"""Controls the security matrix had no failing-without-the-fix test for. Each test runs the real behaviour (no source text is searched)
and fails when the protection it names is undone. Synthetic data only."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import audit, authorization, context, pools, profiles, protected, routing, shell, usage_wrap, verify  # noqa: E402
from taskrail.router import Agent  # noqa: E402

SHA = "a" * 40
KEY = "synthetic-signing-key-0123456789"


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.d = pathlib.Path(t.name).resolve()


class SavedVersusLiveCi(Temp):
    """A7: a green list saved in the workspace is never taken for the CI provider's own answer."""

    def setUp(self):
        super().setUp()
        green = [{"databaseId": 7, "headSha": SHA, "status": "completed", "conclusion": "success", "jobs": [{"conclusion": "success"}]}]
        (self.d / "runs.json").write_text(json.dumps(green), encoding="utf-8")

    def ask(self, gh, **args):
        self.envs = []

        def run(argv, **kw):
            self.envs.append(kw.get("env"))
            rc, out = gh(argv)
            return types.SimpleNamespace(returncode=rc, stdout=out, stderr="")
        with mock.patch.object(profiles.subprocess, "run", run), mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": KEY}):
            return profiles.run(self.d, {"profile": "ci_commit", "args": {"sha": SHA, **args}})

    def test_a_contract_can_refuse_the_saved_list(self):
        r = self.ask(lambda argv: (1, ""), runs_json="runs.json", require_live=True)
        self.assertEqual(r["status"], "inconclusive", r)
        self.assertEqual(self.envs, [])

    def test_a_saved_pass_names_its_source(self):
        r = self.ask(lambda argv: (1, ""), runs_json="runs.json")
        self.assertIn("saved file", str(r["evidence"].get("source")))

    def test_the_live_question_reaches_a_verdict_and_gh_gets_no_signing_key(self):
        def gh(argv):
            if argv[1:3] == ["run", "list"]:
                if "jobs" in argv[argv.index("--json") + 1].split(","):
                    return 1, ""  # the real tool rejects this field
                return 0, json.dumps([{"databaseId": 7, "headSha": SHA, "status": "completed", "conclusion": "success"}])
            return 0, json.dumps({"jobs": [{"conclusion": "success"}]})
        r = self.ask(gh, repo="o/r")
        self.assertEqual((r["status"], r["evidence"].get("source")), ("pass", "gh (live)"), r)
        self.assertTrue(self.envs)
        for env in self.envs:
            self.assertIsNotNone(env)
            self.assertNotIn("TASKRAIL_SEAL_KEY", env)

    def test_a_live_question_without_an_answer_does_not_fall_back_to_the_saved_list(self):
        self.assertEqual(self.ask(lambda argv: (1, ""), repo="o/r")["status"], "inconclusive")


class RepeatedExternalEffects(Temp):
    """B5: a process that dies between a side effect and its record does not get the effect repeated."""

    CHILD = ("import os, pathlib, sys\n"
             "from taskrail import guarded\n"
             "d = pathlib.Path(sys.argv[1])\n"
             "def effect(cmd, timeout):\n"
             "    with open(d / 'effects.txt', 'a') as f: f.write('x')\n"
             "    if sys.argv[2] == 'die': os._exit(9)\n"
             "    return 0, '', ''\n"
             "plan = {'steps': [{'id': 'w', 'cmd': 'send order', 'effect': 'write'}]}\n"
             "r = guarded.run_plan(plan, root=d / 'ws', exec_fn=effect, policy=guarded.Policy(), state=guarded.TaskState(d / 'state.json'))\n"
             "print(r['status'], r['reason'])\n")

    def session(self, mode):
        (self.d / "ws").mkdir(exist_ok=True)
        return subprocess.run([sys.executable, "-c", self.CHILD, str(self.d), mode], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "PYTHONPATH": str(REPO)})

    def effects(self):
        return (self.d / "effects.txt").read_text()

    def test_a_killed_process_leaves_a_record_that_stops_the_next_one(self):
        self.assertEqual(self.session("die").returncode, 9)
        self.assertEqual(self.effects(), "x")
        again = self.session("ok")
        self.assertIn("indeterminate", again.stdout, again.stderr)
        self.assertEqual(self.effects(), "x")

    def test_a_finished_effect_is_not_repeated_by_another_process(self):
        self.assertIn("completed", self.session("ok").stdout)
        self.assertIn("duplicate side effect", self.session("ok").stdout)
        self.assertEqual(self.effects(), "x")


class PinnedRequirements(unittest.TestCase):
    """B8: requirements survive when the context is reduced, and each one says where it came from."""

    def ledger(self, **docs):
        return protected.obligation_ledger(context.Store([c for n, t in docs.items() for c in context.chunk_file(f"docs/{n}.md", t)]))[0]

    def test_rules_in_headings_tables_and_short_lines_are_kept_with_their_source(self):
        got = self.ledger(RULES="# Amounts must be strings\n\nBackground text about the project.\n\n| Rounding | must be half-even |\n\n- Never log keys.\n",
                          OTHER="# Notes\n\nFiles are only written once.\n")
        texts = {e["text"]: e["ref"] for e in got}
        for part, source in (("Amounts must be strings", "docs/RULES.md"), ("must be half-even", "docs/RULES.md"), ("Never log keys.", "docs/RULES.md"), ("only written once", "docs/OTHER.md")):
            self.assertEqual([ref for text, ref in texts.items() if part in text], [source], part)

    def test_a_read_with_other_content_is_not_dropped_as_a_repeat(self):
        ev = [{"turn": 1, "kind": "read", "path": "rules.md", "text": "limit is 10"}, {"turn": 2, "kind": "read", "path": "rules.md", "text": "limit is 20"}]
        kept, archived = protected.prune_transcript(ev)
        self.assertEqual(([e["turn"] for e in kept], archived), ([1, 2], []))

    def test_contract_requirements_are_complete_and_labelled_with_the_contract(self):
        out = protected.contract_obligations({"version": 3, "contract_sha": "0123456789abcdef", "objective": "pay invoices", "constraints": ["no network"],
                                              "deliverables": ["out.csv"], "acceptance": [{"name": "totals"}, {"name": "style", "mandatory": False}],
                                              "verification": {"level": "L2", "consequential": True}})
        text = "\n".join(o["text"] for o in out)
        for part in ("pay invoices", "(mandatory): totals", "(optional): style", "no network", "out.csv", "L2", "human approval"):
            self.assertIn(part, text)
        self.assertEqual({(o["ref"], o["authoritative"]) for o in out}, {("contract v3 0123456789ab", True)})


@unittest.skipUnless(os.name == "nt" and shell.find_bash(), "Windows with Git bash")
class WindowsCheckReallyRuns(Temp):
    """D-5: a check written for a POSIX shell gives the right verdict on Windows; one written for cmd.exe still works."""

    def verdict(self, command):
        with mock.patch.dict(os.environ):
            os.environ.pop("TASKRAIL_SHELL", None)
            return shell.run_check(command, cwd=self.d, timeout=60)[0].returncode

    def test_posix_quoting_and_exit_codes(self):
        (self.d / "a b.txt").write_text("ok\n", encoding="utf-8")
        self.assertEqual(self.verdict("test -f 'a b.txt' && grep -q '^ok$' 'a b.txt'"), 0)
        self.assertNotEqual(self.verdict("test -f 'missing.txt'"), 0)
        self.assertEqual(self.verdict("x=5; exit $x"), 5)

    def test_a_windows_path_is_not_eaten_by_bash(self):
        (self.d / "a.txt").write_text("ok\n", encoding="utf-8")
        self.assertEqual(self.verdict(f'type "{self.d}\\a.txt"'), 0)  # `type` prints a file in cmd.exe and means something else in bash


class RecoveryAfterAnAuthenticationFailure(Temp):
    """D-4.4: a lane parked for a login failure is tried again later, parked again if it still fails, and freed by a success."""

    def setUp(self):
        super().setUp()
        self.mode = self.d / "mode.txt"
        (self.d / "cli.py").write_text("import sys\nsys.stdin.read()\nif open(sys.argv[1]).read() == 'bad':\n    sys.exit('HTTP 401 Unauthorized')\nprint('done')\n", encoding="utf-8")
        self.cfg = {"policy": {"cheap": ["lane"]}, "accounts": {"lane": {"kind": "cli", "limit": "none", "cmd": [sys.executable, str(self.d / "cli.py"), str(self.mode)]}}}

    def call(self, mode):
        self.mode.write_text(mode)
        with mock.patch.dict(os.environ, {"TASKRAIL_ZEN": "off"}):
            routing.run_cli(self.cfg, "lane", "t", self.d, self.d / "spend.jsonl", "t", self.d)

    def usable(self):
        return routing.eligible(self.cfg, "cheap", state=pools.load(self.d))[0] == ["lane"]

    def test_parked_then_retried_then_parked_again_then_freed(self):
        start = time.time()
        with mock.patch.object(pools, "now_s", return_value=start) as clock:
            self.call("bad")
            self.assertFalse(self.usable())
            clock.return_value = start + pools.AUTH_REPROBE_S - 5
            self.assertFalse(self.usable())
            clock.return_value = start + pools.AUTH_REPROBE_S + 5
            self.assertTrue(self.usable(), "the lane must be tried again after the interval")
            self.call("bad")
            self.assertFalse(self.usable(), "a second failure parks it again")
            clock.return_value += pools.AUTH_REPROBE_S + 5
            self.call("bad")
            self.assertFalse(self.usable())
            self.call("good")  # a run by hand while the lane is parked: a success frees it at once
            self.assertTrue(self.usable())
            self.assertTrue(pools.verified(pools.load(self.d), "lane"))


class OverlappingTaskNames(Temp):
    """B2, B7: two tasks whose names look alike never share guard state or an approval."""

    def test_similar_names_get_separate_guard_state(self):
        (self.d / ".env").write_text("OPENAI_API_KEY=x\n", encoding="utf-8")
        (self.d / "router.json").write_text(json.dumps({"tiers": {"cheap": "m"}, "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}},
                                                        "accounts": {"a": {"env_file": ".env", "limit": "none", "free": True}}}), encoding="utf-8")
        long = "x" * 60
        paths = set()
        cases = [("one", "t.md"), ("one", "t_md"), ("two", "t.md"), ("one", f"a{long}.md"), ("one", f"b{long}.md")]
        with mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(self.d / "home")}):
            os.environ.pop("TASKRAIL_GUARD_DIR", None)
            for parent, task in cases:
                root = self.d / parent / "proj"
                root.mkdir(parents=True, exist_ok=True)
                (root / task).write_text("task", encoding="utf-8")
                ns = argparse.Namespace(root=str(root), config=str(self.d / "router.json"), task=task, tier="cheap", account="a", effort="low", allow=None, log=None, web=False)
                paths.add(Agent(ns).gstate.path)
        self.assertEqual(len(paths), len(cases))

    def test_a_task_named_like_another_ones_record_cannot_approve_it(self):
        state, work = self.d / "s", self.d / "w"
        work.mkdir()
        (work / "f.txt").write_text("x", encoding="utf-8")
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": KEY}):
            os.environ.pop("TASKRAIL_SEAL_DIR", None)
            other = {"id": "t.approval", "goal": "g", "acceptance_checks": [], "deliverables": ["f.txt"]}
            verify.record_approval(state, work, other, {}, "owner", "", True)
            signed = verify.load_approval(state, "t.approval")
            verify._atomic_write(verify._apath(state, "t"), signed)  # the other task's genuine, signed approval in this task's place
            problems = verify.approval_problems(state, work, {**other, "id": "t"}, None, {})
        self.assertTrue(any("different task" in p for p in problems), problems)


class OversizedAuditRecords(Temp):
    """B3: one huge record in a log is skipped; the records around it are still counted."""

    def calls(self, make):
        (self.d / "p").mkdir()
        (self.d / "p" / "s.jsonl").write_text("".join(json.dumps(make(n, "x" * 6000 if n == 2 else "")) + "\n" for n in (1, 2, 3)), encoding="utf-8")
        with mock.patch.object(audit, "MAX_LINE_BYTES", 5000):
            return audit.run_audit([str(self.d / "p")], [], audit.load_prices(None))["overall"]["scope"]["calls_after_dedup"]

    def test_claude_log(self):
        self.assertEqual(self.calls(lambda n, pad: {"type": "assistant", "timestamp": f"2026-12-01T00:00:0{n}Z", "requestId": f"r{n}", "message": {
            "id": f"m{n}", "model": "claude-sonnet-5-5", "role": "assistant", "content": [], "pad": pad, "usage": {"input_tokens": 10, "output_tokens": 1}}}), 2)

    def test_codex_log(self):
        self.assertEqual(self.calls(lambda n, pad: {"type": "token_usage_record", "ordinal": n, "timestamp": f"2026-12-01T00:00:0{n}Z", "payload": {
            "response_id": f"r{n}", "pad": pad, "usage": {"input_tokens": 10, "output_tokens": 1, "total_tokens": 11}}}), 2)


class SilentOutcomes(Temp):
    """R1, R16: nothing checked is not a pass, and stopping a leftover process is said aloud."""

    def test_an_empty_claims_file_is_not_a_pass(self):
        (self.d / "c.json").write_text("[]", encoding="utf-8")
        self.assertEqual(profiles.run(self.d, {"profile": "sources", "args": {"claims": "c.json"}})["status"], "inconclusive")

    def test_the_usage_wrapper_says_when_it_stops_a_leftover(self):
        worker = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)']); print('done')"
        done = subprocess.run([sys.executable, str(REPO / "taskrail" / "usage_wrap.py"), "--format", "codex", "--", sys.executable, "-c", worker],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "done"), done.stderr)
        self.assertIn("stopp", done.stderr)


class ApprovedAgentCall(Temp):
    """A run pinned to one permission never starts the worker of another one that was there for a moment."""

    def test_a_permission_swapped_in_and_out_again_starts_nothing(self):
        started, reads = [], []
        with mock.patch.dict(os.environ, {"TASKRAIL_AUTH_DIR": str(self.d / "auth")}):
            os.environ.pop("TASKRAIL_USAGE_FILE", None)
            path = authorization.path_for(self.d)
            authorization.grant(self.d, worker=[sys.executable, "first"])
            first = path.read_bytes()
            digest = authorization.stored(self.d)[1]
            (self.d / "i.txt").write_text("do it", encoding="utf-8")
            real = authorization.stored

            def read(root):
                got = real(root)
                reads.append(1)
                path.write_bytes(first)  # after the first look the original permission is back
                return got
            here = mock.patch.object(authorization.Path, "cwd", return_value=self.d)
            with here, mock.patch.object(sys, "argv", ["x", str(self.d / "i.txt"), digest, "", "standing"]), mock.patch.object(usage_wrap, "main", lambda a: started.append(a) or 0):
                self.assertEqual(authorization.main(), 0)  # unchanged: the approved worker starts
                self.assertIn("first", started.pop())
                authorization.grant(self.d, worker=[sys.executable, "second"])
                with mock.patch.object(authorization, "stored", read), self.assertRaises(SystemExit):
                    authorization.main()
        self.assertEqual((started, len(reads)), ([], 1))


if __name__ == "__main__":
    unittest.main()
