import unittest

from taskrail import oai_messages as om


class AdapterTest(unittest.TestCase):
    def test_round_trip_tool_use(self):
        msgs = [{"role": "user", "content": "do it"},
                {"role": "assistant", "content": [{"type": "text", "text": "ok"},
                                                  {"type": "tool_use", "id": "c1", "name": "run", "input": {"cmd": "ls"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "exit 0\na"}]}]
        items = om.to_input("SYS", msgs)
        self.assertEqual(items[0], {"role": "developer", "content": "SYS"})
        self.assertEqual(items[2], {"role": "assistant", "content": "ok"})
        self.assertEqual(items[3]["type"], "function_call")
        self.assertEqual(items[3]["arguments"], '{"cmd": "ls"}')
        self.assertEqual(items[4], {"type": "function_call_output", "call_id": "c1", "output": "exit 0\na"})

    def test_from_response(self):
        d = {"id": "r", "status": "completed", "output": [
            {"type": "reasoning"},
            {"type": "message", "content": [{"type": "output_text", "text": "hi"}]},
            {"type": "function_call", "call_id": "c2", "name": "read_file", "arguments": '{"path": "a"}'}]}
        r = om.from_response(d)
        self.assertEqual(r["stop_reason"], "tool_use")
        self.assertEqual(r["content"][0], {"type": "text", "text": "hi"})
        self.assertEqual(r["content"][1]["input"], {"path": "a"})

    def test_truncated_and_incomplete(self):
        d = {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
             "output": [{"type": "function_call", "call_id": "c", "name": "write_file", "arguments": '{"path": "a", "cont'}]}
        r = om.from_response(d)
        self.assertEqual(r["stop_reason"], "max_tokens")
        self.assertTrue(r["content"][0]["_truncated"])
        self.assertEqual(om.from_response({"output": []})["stop_reason"], "end_turn")


if __name__ == "__main__":
    unittest.main()
