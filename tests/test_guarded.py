"""Adversarial tests for guarded execution. A tiny fake shell stands in for bash; no model, no network, no spend."""
import argparse
import json
import re
import tempfile
import unittest
from pathlib import Path

from taskrail import guarded
from taskrail.shell import find_bash
from taskrail.guarded import Policy, TaskState, run_plan


class FakeShell:
    """echo X | fail | write F TEXT | read F | check F WORD (rc 0 if file contains WORD)."""

    def __init__(self, root):
        self.root, self.calls = Path(root), []

    def __call__(self, cmd, timeout):
        self.calls.append(cmd)
        w = cmd.split(" ", 2)
        if w[0] == "echo":
            return 0, cmd[5:] + "\n", ""
        if w[0] == "fail":
            return 1, "boom\n", "err"
        if w[0] == "write":
            (self.root / w[1]).write_text(w[2] if len(w) > 2 else "", encoding="utf-8")
            return 0, "", ""
        if w[0] == "read":
            return 0, (self.root / w[1]).read_text(encoding="utf-8"), ""
        if w[0] == "build":  # a write step that fails until F contains "fixed"
            ok = "fixed" in (self.root / w[1]).read_text(encoding="utf-8")
            if ok:
                (self.root / "built.txt").write_text("built", encoding="utf-8")
            return (0, "", "") if ok else (2, "", "typo")
        if w[0] == "check":
            return (0, "ok\n", "") if w[2] in (self.root / w[1]).read_text(encoding="utf-8") else (1, "missing\n", "")
        return 127, "", "unknown"


def step(i, cmd, **kw):
    return dict(id=i, cmd=cmd, **kw)


class GuardedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "work"
        self.root.mkdir()
        (self.root / "a.txt").write_text("hello", encoding="utf-8")
        self.sh = FakeShell(self.root)
        self.state = TaskState(Path(self.tmp.name) / "state" / "s.json")
        self.certs = Path(self.tmp.name) / "state" / "certs.jsonl"
        self.pol = Policy(deny=re.compile(r"\.secrets|git\s+push"))

    def go(self, plan, **kw):
        return run_plan(plan, root=self.root, exec_fn=self.sh, policy=kw.pop("policy", self.pol), state=self.state,
                        cert_path=self.certs, **kw)

    def test_happy_path_runs_all_steps_and_writes_certificates(self):
        r = self.go({"steps": [step("w", "write b.txt ok", writes=["b.txt"]), step("c", "check b.txt ok", effect="pure", after=["w"]),
                               step("e", "echo done", effect="pure", after=["c"])]})
        self.assertEqual((r["status"], r["executed"], r["bypassed_model_requests"]), ("completed", 3, 2))
        rows = [json.loads(x) for x in self.certs.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([x["kind"] for x in rows], ["step", "step", "step", "plan"])
        self.assertTrue(all(x["stdout_sha"] and x["cmd_sha"] and x["status"] == "passed" for x in rows[:3]))
        self.assertEqual(rows[-1]["bypassed_model_requests"], 2)

    def test_failed_guard_returns_control_and_skips_the_rest(self):
        r = self.go({"steps": [step("c", "check a.txt WRONG", effect="pure"), step("e", "echo never", effect="pure", after=["c"])]})
        self.assertEqual((r["status"], r["halted_at"], r["executed"]), ("halted", "c", 1))
        self.assertNotIn("echo never", self.sh.calls)
        self.assertIn("missing", r["text"])

    def test_custom_guards(self):
        r = self.go({"steps": [step("e", "echo hello world", effect="pure", guard={"stdout_contains": "world", "return_code": 0})]})
        self.assertEqual(r["status"], "completed")
        r = self.go({"steps": [step("e", "echo hello", effect="pure", guard={"stdout_not_contains": "hello"})]})
        self.assertEqual(r["status"], "halted")

    def test_pure_step_that_changes_files_is_a_violation_and_tainted(self):
        r = self.go({"steps": [step("p", "write c.txt sneaky", effect="pure")]})
        self.assertEqual((r["status"], r["halted_at"]), ("halted", "p"))
        self.assertIn("unexpected state change", r["reason"])
        self.assertIn("rejected", self.go({"steps": [step("p", "write c.txt sneaky", effect="pure")]})["status"])

    def test_stale_read_halts_before_any_step_runs(self):
        self.state.observe(self.root, "a.txt")
        (self.root / "a.txt").write_text("changed behind the model's back", encoding="utf-8")
        r = self.go({"steps": [step("c", "check a.txt hello", effect="pure", reads=["a.txt"])]})
        self.assertEqual((r["status"], r["executed"]), ("halted", 0))
        self.assertIn("stale decision", r["reason"])
        self.assertEqual(self.sh.calls, [])

    def test_declared_writes_refresh_observation(self):
        self.state.observe(self.root, "a.txt")
        r = self.go({"steps": [step("w", "write a.txt hello2", writes=["a.txt"]),
                               step("c", "check a.txt hello2", effect="pure", reads=["a.txt"], after=["w"])]})
        self.assertEqual(r["status"], "completed")

    def test_duplicate_write_is_refused_unless_idempotent(self):
        self.assertEqual(self.go({"steps": [step("w", "write d.txt x")]})["status"], "completed")
        r = self.go({"steps": [step("w", "write d.txt x")]})
        self.assertEqual(r["status"], "halted")
        self.assertIn("duplicate side effect", r["reason"])
        self.assertEqual(self.go({"steps": [step("w", "write d.txt x", idempotent=True)]})["status"], "completed")

    def test_failed_write_can_be_retried_after_the_files_change(self):
        # Issue #4 item 2: a failed write is not "done"; once the cause is fixed the same command may run again.
        self.assertEqual(self.go({"steps": [step("b", "build a.txt")]})["status"], "halted")
        (self.root / "a.txt").write_text("fixed", encoding="utf-8")
        r = self.go({"steps": [step("b", "build a.txt")]})
        self.assertEqual(r["status"], "completed", r.get("reason"))
        self.assertTrue((self.root / "built.txt").exists())
        r = self.go({"steps": [step("b", "build a.txt")]})  # a SUCCESSFUL write is still a duplicate side effect
        self.assertIn("duplicate side effect", r["reason"])

    def test_failed_write_retry_without_any_change_is_refused(self):
        self.assertEqual(self.go({"steps": [step("b", "build a.txt")]})["status"], "halted")
        n = len(self.sh.calls)
        r = self.go({"steps": [step("e", "echo x", effect="pure"), step("b", "build a.txt", after=["e"])]})  # a different plan, same state
        self.assertEqual(r["status"], "halted")
        self.assertIn("failed earlier and nothing has changed", r["reason"])
        self.assertEqual(self.sh.calls[n:], ["echo x"])

    def test_tree_too_large_is_unknown_not_a_violation(self):
        # Issue #4 item 3: over snapshot_limit, pure steps must not be flagged, and nothing may be cached against a constant key.
        for i in range(5):
            (self.root / f"f{i}.txt").write_text("x", encoding="utf-8")
        pol = Policy(deny=re.compile(r"\.secrets"), snapshot_limit=2)
        plan = {"steps": [step("c", "check a.txt hello", effect="pure")]}
        r = self.go(plan, policy=pol)
        self.assertEqual(r["status"], "completed", r.get("reason"))
        self.assertIn("state_unknown", r)
        n = len(self.sh.calls)
        self.assertEqual(self.go(plan, policy=pol)["reused"], 0)
        self.assertEqual(len(self.sh.calls), n + 1)

    def test_no_automatic_retry_of_an_identical_failed_plan(self):
        plan = {"steps": [step("c", "check a.txt NOPE", effect="pure")]}
        self.assertEqual(self.go(plan)["status"], "halted")
        n = len(self.sh.calls)
        r = self.go(plan)
        self.assertEqual((r["status"], len(self.sh.calls)), ("rejected", n))
        (self.root / "a.txt").write_text("NOPE", encoding="utf-8")
        self.assertEqual(self.go(plan)["status"], "completed")

    def test_denied_and_approval_commands_reject_the_whole_plan_untouched(self):
        for cmd in ("echo x > .secrets/k", "git push origin main", "curl http://example.com/x", "rm -rf build", "pip install evil"):
            self.sh.calls.clear()
            r = self.go({"steps": [step("ok", "echo fine", effect="pure"), step("bad", cmd)]})
            self.assertEqual((r["status"], self.sh.calls), ("rejected", []), cmd)

    def test_malformed_plans_are_rejected_without_executing(self):
        bad = [{"steps": []}, {"steps": "x"}, {"steps": [step("a", "echo 1", after=["zz"])]},
               {"steps": [step("a", "echo 1", after=["b"]), step("b", "echo 2", after=["a"])]},
               {"steps": [step("a", "echo 1", guard={"exec": 1})]}, {"steps": [step("a b", "echo 1")]},
               {"steps": [step("a", "echo 1"), step("a", "echo 2")]}, {"steps": [step("a", "echo 1", effect="magic")]},
               {"steps": [step("a", "echo 1", reads=["../../etc/passwd"])]},
               {"steps": [step(str(i), "echo 1") for i in range(40)]}, {"steps": [step("a", "")]}]
        pol = Policy(deny=self.pol.deny, path_ok=lambda p: ".." not in p)
        for p in bad:
            self.assertEqual(self.go(p, policy=pol)["status"], "rejected", p)
        self.assertEqual(self.sh.calls, [])

    def test_conditional_branch_runs_only_when_the_condition_holds(self):
        plan = {"steps": [step("t", "check a.txt hello", effect="pure", on_fail="continue"),
                          step("diag", "echo diagnosing", effect="pure", when={"step": "t", "outcome": "fail"}),
                          step("done", "echo all good", effect="pure", when={"step": "t", "outcome": "pass"})]}
        r = self.go(plan)
        self.assertEqual(r["status"], "completed")
        self.assertIn("echo all good", self.sh.calls)
        self.assertNotIn("echo diagnosing", self.sh.calls)
        self.sh.calls.clear()
        (self.root / "a.txt").write_text("other", encoding="utf-8")
        r = self.go(plan)
        self.assertIn("echo diagnosing", self.sh.calls)
        self.assertNotIn("echo all good", self.sh.calls)

    def test_independent_pure_steps_run_as_one_parallel_level(self):
        r = self.go({"steps": [step("a", "echo 1", effect="pure"), step("b", "echo 2", effect="pure"),
                               step("c", "echo 3", effect="pure", after=["a", "b"])]})
        self.assertEqual((r["status"], r["executed"]), ("completed", 3))
        self.assertEqual(self.sh.calls[-1], "echo 3")

    def test_pure_results_are_reused_only_for_an_unchanged_tree(self):
        plan = {"steps": [step("c", "check a.txt hello", effect="pure")]}
        self.go(plan)
        n = len(self.sh.calls)
        r = self.go({"steps": [step("c2", "check a.txt hello", effect="pure")]})
        self.assertEqual((r["reused"], r["executed"], len(self.sh.calls)), (1, 0, n))
        (self.root / "a.txt").write_text("hello again", encoding="utf-8")
        r = self.go({"steps": [step("c3", "check a.txt hello", effect="pure")]})
        self.assertEqual((r["reused"], r["executed"]), (0, 1))
        r = self.go({"steps": [step("v", "echo vol", effect="pure", volatile=True)]})
        r = self.go({"steps": [step("v2", "echo vol", effect="pure", volatile=True)]})
        self.assertEqual(r["reused"], 0)

    def test_budgets(self):
        pol = Policy(deny=self.pol.deny, max_steps_per_task=3)
        self.go({"steps": [step("a", "echo 1", effect="pure"), step("b", "echo 2", effect="pure")]}, policy=pol)
        r = self.go({"steps": [step("c", "echo 3", effect="pure"), step("d", "echo 4", effect="pure")]}, policy=pol)
        self.assertEqual(r["status"], "rejected")
        self.assertIn("budget", r["reason"])
        ticks = iter(range(0, 10000, 400))
        r = run_plan({"steps": [step("a", "echo 1"), step("b", "echo 2", after=["a"])]}, root=self.root, exec_fn=self.sh,
                     policy=Policy(deny=self.pol.deny, max_plan_s=500), state=TaskState(), clock=lambda: next(ticks))
        self.assertEqual(r["status"], "halted")
        self.assertIn("time budget", r["reason"])

    def test_evidence_refs_send_identical_large_output_once(self):
        big = "x" * 500
        (self.root / "big.txt").write_text(big, encoding="utf-8")
        a = guarded.present(big, self.state, True)
        b = guarded.present(big, self.state, True)
        self.assertEqual(a, big)
        self.assertIn("identical to output already shown", b)
        self.assertEqual(guarded.present(big + "y", self.state, True), big + "y")
        self.assertEqual(guarded.present(big, self.state, False), big)

    def test_state_persists_and_is_per_task(self):
        self.go({"steps": [step("w", "write z.txt 1")]})
        again = TaskState(self.state.path)
        self.assertIn(guarded.sha("write z.txt 1"), again.d["write_done"])
        self.assertEqual(TaskState(Path(self.tmp.name) / "other.json").d["write_done"], [])

    def test_optimizer_keeps_only_outcome_equal_cheaper_plans(self):
        plan = {"steps": [step("a", "echo 1", effect="pure"), step("b", "echo 1", effect="pure"),
                          step("c", "echo 2", effect="pure", after=["a", "b"])]}

        def scen(p):
            ids = [s["id"] for s in p["steps"]]
            return ("same", tuple(s["cmd"] for s in p["steps"] if s["id"] == "c")), len(ids)
        best, rep = guarded.optimize_plan(plan, scen)
        self.assertLess(len(best["steps"]), len(plan["steps"]))
        self.assertTrue(any(t["accepted"] for t in rep["tried"]))

        def lying(p):
            return ("different" if len(p["steps"]) < 3 else "same", ()), len(p["steps"])
        best2, rep2 = guarded.optimize_plan(plan, lying)
        self.assertEqual(best2, plan)
        self.assertFalse(any(t["accepted"] for t in rep2["tried"]))


@unittest.skipUnless(find_bash(), "needs bash like the router")
class RouterIntegrationTests(unittest.TestCase):
    def test_agent_tool_run_plan_uses_the_same_executor_and_denylist(self):
        from taskrail.router import Agent
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "router.json").write_text(json.dumps({
                "tiers": {"cheap": "m"}, "accounts": {"main": {"api_key_env": "TR_TEST_KEY", "limit": "none", "free": True}},
                "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}}, "spend_log": "s.jsonl"}), encoding="utf-8")
            import os
            os.environ["TR_TEST_KEY"] = "test"
            self.addCleanup(os.environ.pop, "TR_TEST_KEY", None)
            ns = argparse.Namespace(root=str(root), config=str(root / "router.json"), task="t", tier="cheap", account="main",
                                    effort="low", allow=None, log=None, web=False, max_searches=0, max_tokens=None,
                                    guarded=True, evidence_refs=False, guard_dir=str(root / "g"))
            ag = Agent(ns)
            self.assertIn("run_plan", [t["name"] for t in ag.tools])
            out = ag.tool("run_plan", {"plan": {"steps": [step("a", "echo hi", effect="pure"), step("b", "echo there", effect="pure", after=["a"])]}})
            self.assertIn("completed", out)
            self.assertIn("there", out)
            out = ag.tool("run_plan", {"plan": {"steps": [step("a", "echo x > .secrets/k")]}})
            self.assertIn("rejected", out)
            self.assertTrue((root / "g" / "certificates.jsonl").exists())
            ns.guarded = False
            self.assertNotIn("run_plan", [t["name"] for t in Agent(ns).tools])


    def test_scripted_sequential_chain_native_vs_guarded_call_counts(self):
        """SYNTHETIC, scripted stand-in for a model that issues one command per turn (no real model, no spend).
        Proves the mechanism end to end through the router loop; says nothing about real models."""
        from taskrail import router
        from taskrail.router import Agent
        import os
        cmds = ["echo one > a.txt", "echo two > b.txt", "cat a.txt b.txt > c.txt", "grep -c o c.txt"]

        def make(root, guarded_flag):
            (root / "router.json").write_text(json.dumps({
                "tiers": {"cheap": "m"}, "accounts": {"main": {"api_key_env": "TR_TEST_KEY", "limit": "none", "free": True}},
                "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}}, "spend_log": "s.jsonl"}), encoding="utf-8")
            ns = argparse.Namespace(root=str(root), config=str(root / "router.json"), task="t", tier="cheap", account="main", effort="low",
                                    allow=None, log=None, web=False, max_searches=0, max_tokens=None, guarded=guarded_flag,
                                    evidence_refs=False, guard_dir=str(root / "g"), max_turns=20)
            return Agent(ns), ns

        def script(ag, guarded_flag):
            state = {"n": 0}

            def call(msgs, prev, ctx):
                state["n"] += 1
                if guarded_flag:
                    if state["n"] == 1:
                        steps = [dict(id=f"s{i}", cmd=c, effect="write", after=[f"s{i - 1}"] if i else []) for i, c in enumerate(cmds)]
                        return {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "p1", "name": "run_plan", "input": {"plan": {"steps": steps}}}]}
                elif state["n"] <= len(cmds):
                    return {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": f"c{state['n']}", "name": "run", "input": {"cmd": cmds[state["n"] - 1]}}]}
                return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]}
            ag.call = call
            return state

        os.environ["TR_TEST_KEY"] = "test"
        self.addCleanup(os.environ.pop, "TR_TEST_KEY", None)
        out = {}
        for flag in (False, True):
            with tempfile.TemporaryDirectory() as d:
                root = Path(d)
                ag, ns = make(root, flag)
                st = script(ag, flag)
                self.assertEqual(router.run_anthropic(ag, ns, "task"), 0)
                out[flag] = (st["n"], (root / "c.txt").read_text(encoding="utf-8").split())
        self.assertEqual(out[False][1], out[True][1])          # same final state
        self.assertEqual((out[False][0], out[True][0]), (5, 2))   # 5 requests natively, 2 with one plan

if __name__ == "__main__":
    unittest.main()
