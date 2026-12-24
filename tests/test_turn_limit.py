"""Issue #4 item 6: at the turn limit the final-report request must carry the pending tool results (OpenAI Responses API
rejects unanswered function calls) and a failing summary request must not crash the run. Fake agents; no network, no spend."""
import argparse, io, json, tempfile, unittest, contextlib, pathlib

from taskrail import router


class FakeOpenAI:
    provider = "openai"

    def __init__(self, fail_final=False):
        self.calls, self.fail_final = [], fail_final

    def call(self, items, prev, ctx):
        self.calls.append(items)
        if any(i.get("role") == "user" and "Turn limit" in str(i.get("content")) for i in items):
            if self.fail_final:
                raise RuntimeError("HTTP 400")
            return {"id": "r-final", "output": [{"type": "message", "content": [{"text": "report"}]}]}
        n = len(self.calls)
        return {"id": f"r{n}", "output": [{"type": "function_call", "name": "t", "call_id": f"c{n}", "arguments": "{}"}]}

    def tool(self, name, args):
        return "ok"

    def note(self, _):
        pass


class FakeAnthropic(FakeOpenAI):
    provider = "anthropic"
    system_text = ""

    def call(self, msgs, prev, ctx):
        self.calls.append(json.loads(json.dumps(msgs)))
        if "Turn limit" in json.dumps(msgs[-1]):
            return {"content": [{"type": "text", "text": "report"}], "stop_reason": "end_turn"}
        n = len(self.calls)
        return {"content": [{"type": "tool_use", "id": f"u{n}", "name": "t", "input": {}}], "stop_reason": "tool_use"}


class TurnLimit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.task = pathlib.Path(self.tmp.name) / "t.md"
        self.task.write_text("do it", encoding="utf-8")

    def run_loop(self, ag):
        a = argparse.Namespace(task=str(self.task), max_turns=2, mode="native")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = router.run_api(ag, a)
        return rc, buf.getvalue()

    def test_openai_final_request_answers_pending_calls(self):
        ag = FakeOpenAI()
        rc, out = self.run_loop(ag)
        self.assertEqual(rc, 3)
        final = ag.calls[-1]
        outs = [i for i in final if i.get("type") == "function_call_output"]
        self.assertEqual([o["call_id"] for o in outs], ["c2"])
        self.assertIn("report", out)

    def test_one_extra_request_only_and_a_late_tool_call_is_not_executed(self):
        for cls in (FakeOpenAI, FakeAnthropic):
            ag, ran = cls(), []
            ag.tool = lambda name, args: ran.append(name) or "ok"
            real = ag.call
            def stubborn(items, prev, ctx, real=real, ag=ag):  # asks for a tool even when told that the limit is reached
                n = len(ag.calls)
                r = real(items, prev, ctx)
                if n < 2:
                    return r
                return ({"id": "x", "output": [{"type": "function_call", "name": "t", "call_id": "late", "arguments": "{}"}]} if ag.provider == "openai"
                        else {"content": [{"type": "tool_use", "id": "late", "name": "t", "input": {}}], "stop_reason": "tool_use"})
            ag.call = stubborn
            rc, _ = self.run_loop(ag)
            self.assertEqual((rc, len(ag.calls), len(ran)), (3, 3, 2), cls.__name__)  # 2 turns + 1 report; tools of the 2 turns only

    def test_a_limit_the_caller_gave_also_holds_in_the_long_context_modes(self):
        from taskrail import bounded
        a = argparse.Namespace(max_turns=2, max_turns_given=True)
        self.assertEqual(bounded._turns(a), 2)
        a.max_turns_given = False
        self.assertEqual(bounded._turns(a), 40)

    def test_failed_final_request_does_not_crash(self):
        rc, out = self.run_loop(FakeOpenAI(fail_final=True))
        self.assertEqual(rc, 3)
        self.assertIn("final report request failed", out)

    def test_anthropic_final_request_keeps_roles_alternating(self):
        ag = FakeAnthropic()
        rc, out = self.run_loop(ag)
        self.assertEqual(rc, 3)
        roles = [m["role"] for m in ag.calls[-1]]
        self.assertTrue(all(roles[i] != roles[i + 1] for i in range(len(roles) - 1)), roles)
        self.assertEqual(ag.calls[-1][-1]["content"][0]["type"], "tool_result")


if __name__ == "__main__":
    unittest.main()
