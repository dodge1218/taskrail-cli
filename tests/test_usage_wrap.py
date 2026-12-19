from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
WRAPPER = REPO_ROOT / "taskrail" / "usage_wrap.py"


class UsageWrapTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_wrapper(
        self,
        fmt: str,
        worker_code: str,
        *,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        usage_path = self.workdir / f"{fmt}-usage.json"
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["TASKRAIL_USAGE_FILE"] = str(usage_path)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(WRAPPER), "--format", fmt, "--", sys.executable, "-u", "-c", worker_code],
            cwd=self.workdir,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_codex_turn_completed_usage_and_stdout_passthrough(self) -> None:
        worker_code = """
import json
print(json.dumps({
    'type': 'turn.completed',
    'usage': {'input_tokens': 10, 'cached_input_tokens': 3, 'output_tokens': 5},
}), flush=True)
print(json.dumps({
    'type': 'turn.completed',
    'usage': {'input_tokens': 7, 'cached_input_tokens': 2, 'output_tokens': 11},
}), flush=True)
"""
        completed = self.run_wrapper("codex", worker_code)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        stdout_lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(stdout_lines), 2)
        self.assertEqual(json.loads(stdout_lines[0])["type"], "turn.completed")
        self.assertEqual(json.loads(stdout_lines[1])["usage"]["output_tokens"], 11)

        usage = json.loads((self.workdir / "codex-usage.json").read_text(encoding="utf-8"))
        self.assertEqual(
            usage,
            {
                "tokens": 38,
                "input": 17,
                "cached": 5,
                "output": 16,
                "source": "codex",
            },
        )

    def test_claude_result_usage_and_stdout_passthrough(self) -> None:
        worker_code = """
import json
print(json.dumps({
    'type': 'result',
    'usage': {
        'input_tokens': 12,
        'cache_creation_input_tokens': 4,
        'cache_read_input_tokens': 6,
        'output_tokens': 8,
    },
}), flush=True)
"""
        completed = self.run_wrapper("claude", worker_code)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        stdout_lines = [line for line in completed.stdout.splitlines() if line.strip()]
        self.assertEqual(len(stdout_lines), 1)
        self.assertEqual(json.loads(stdout_lines[0])["type"], "result")

        usage = json.loads((self.workdir / "claude-usage.json").read_text(encoding="utf-8"))
        self.assertEqual(
            usage,
            {
                "tokens": 30,
                "input": 16,
                "cached": 6,
                "output": 8,
                "source": "claude",
            },
        )

    def test_budget_exceeded_stops_child_quickly_and_writes_usage(self) -> None:
        worker_code = """
import json
import time
print(json.dumps({
    'type': 'turn.completed',
    'usage': {'input_tokens': 20, 'cached_input_tokens': 0, 'output_tokens': 5},
}), flush=True)
time.sleep(5)
"""
        started = time.monotonic()
        completed = self.run_wrapper("codex", worker_code, extra_env={"TASKRAIL_MAX_TOKENS": "10"})
        elapsed = time.monotonic() - started
        self.assertEqual(completed.returncode, 3, completed.stderr)
        self.assertLess(elapsed, 4.0)
        self.assertIn("STOPPED: task token budget exceeded", completed.stderr)

        usage = json.loads((self.workdir / "codex-usage.json").read_text(encoding="utf-8"))
        self.assertEqual(usage["tokens"], 25)
        self.assertEqual(usage["input"], 20)
        self.assertEqual(usage["cached"], 0)
        self.assertEqual(usage["output"], 5)
        self.assertEqual(usage["source"], "codex")


class ClaudeStreamUsageTest(unittest.TestCase):
    def test_assistant_events_dedupe_by_message_id(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("usage_wrap", Path(__file__).resolve().parents[1] / "taskrail" / "usage_wrap.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        t = mod.UsageTracker("claude")
        ev = lambda mid, i, c, o: json.dumps({"type": "assistant", "message": {"id": mid, "usage": {"input_tokens": i, "cache_read_input_tokens": c, "output_tokens": o}}})
        t.ingest(ev("a", 10, 100, 5), 0)
        t.ingest(ev("a", 10, 100, 5), 1)  # second content block of the same API call
        t.ingest(ev("b", 20, 200, 7), 2)
        self.assertEqual(t.payload()["tokens"], 342)


if __name__ == "__main__":
    unittest.main()
