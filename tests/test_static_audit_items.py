"""Regression tests for items from the 20 Dec static review that were checked against the integrated tree (synthetic data).

Item 3: valid-but-unexpected JSON in transcripts must not abort an audit run.
Item 6: secret-looking path variants are denied by the file tool.
Item 7: one strict task-id grammar, including names Windows treats specially.
"""
from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from taskrail import audit, router, verify  # noqa: E402

BAD_ROWS = [
    '[]', '5', 'null', '"x"',
    # tool_use whose name / id are not strings
    '{"type":"assistant","message":{"usage":{"input_tokens":1,"output_tokens":1},"content":[{"type":"tool_use","name":5,"input":[1]}]}}',
    '{"type":"assistant","message":{"usage":{"input_tokens":1,"output_tokens":1},"content":[{"type":"tool_use","id":["a"],"name":"Bash","input":{}}]}}',
    '{"type":"assistant","message":{"usage":{"input_tokens":1,"output_tokens":1},"content":[{"type":"tool_use","name":"Bash","input":{}}]}}',
    # non-string text and an unhashable tool_use_id
    '{"type":"assistant","message":{"usage":{"input_tokens":1,"output_tokens":1},"content":[{"type":"text","text":5}]}}',
    '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":["a"],"content":"x"}]}}',
    # codex call ids that are not strings
    '{"type":"response_item","payload":{"type":"function_call","call_id":["a"],"name":"shell","arguments":"{}"}}',
    '{"type":"response_item","payload":{"type":"function_call_output","call_id":{"a":1},"output":"x"}}',
]


class AuditToleratesUnexpectedShapes(unittest.TestCase):
    def test_each_shape_is_skipped_not_fatal(self):
        for row in BAD_ROWS:
            with self.subTest(row=row[:70]), tempfile.TemporaryDirectory() as d:
                f = pathlib.Path(d) / "s.jsonl"
                f.write_text(row + "\n", encoding="utf-8")
                audit.run_audit([str(f)], [], {}, cache_dir=None)  # must not raise

    def test_a_good_record_is_still_counted_next_to_bad_ones(self):
        good = {"type": "assistant", "timestamp": "2026-12-22T10:00:00Z", "requestId": "r1",
                "message": {"id": "m1", "role": "assistant", "model": "claude-opus-4",
                            "usage": {"input_tokens": 10, "output_tokens": 5}, "content": [{"type": "text", "text": "hi"}]}}
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "s.jsonl"
            f.write_text("\n".join(["[]", json.dumps(good), "5"]) + "\n", encoding="utf-8")
            res = audit.run_audit([str(f)], [], {}, cache_dir=None)
        scope = res["by_source"]["claude"]["scope"]
        self.assertEqual(scope["calls_after_dedup"], 1)   # the good record is counted; the bad lines contribute nothing
        self.assertEqual(res["by_source"]["claude"]["tokens"]["total_processed"], 15)


class FileToolDeniesSecretVariants(unittest.TestCase):
    def test_denied(self):
        for p in (".env", ".env.local", ".env.production", "app/.env.backup", ".env~", "app/.env.local~", ".aws/credentials", "id_rsa", "x.pem", ".ENV"):
            with self.subTest(path=p):
                self.assertTrue(router.DENY_PATH.search(p))

    def test_ordinary_names_are_not_denied(self):
        for p in ("env.txt", ".environment", "environment.py", "src/main.py", "README.md"):
            with self.subTest(path=p):
                self.assertFalse(router.DENY_PATH.search(p))


class TaskIdGrammar(unittest.TestCase):
    def test_rejected(self):
        for t in ("", "..", "../x", "a/b", "a\\b", "C:evil", "a\x00b", "x" * 129, "a.", "con", "CON", "nul.txt", "com1", "lpt9.x", "aux", "prn"):
            with self.subTest(task_id=t):
                self.assertFalse(verify.valid_task_id(t))
                with self.assertRaises(ValueError):
                    verify.check_task_id(t)

    def test_accepted_including_real_ids(self):
        for t in ("task-1797922853203809100", "ok_1", "x.y", "comx", "a-b.c"):
            with self.subTest(task_id=t):
                self.assertTrue(verify.valid_task_id(t))


if __name__ == "__main__":
    unittest.main()
