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
                "tokens": 33,  # 17 input (5 of them cached, counted once) + 16 output; was 38 before the issue #4 item 5 fix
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
                "input": 22,  # 12 fresh + 4 cache write + 6 cache read: input includes cached for both CLIs
                "cached": 6,
                "output": 8,
                "source": "claude",
                "cache_write": 4,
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

    def test_budget_stop_kills_grandchild(self) -> None:
        # Issue #4 item 1: the wrapper must stop the worker's whole tree. The worker spawns a grandchild that would write a
        # marker file after 3 s, then emits usage over the cap; the marker must never appear.
        marker = self.workdir / "grandchild-survived.txt"
        worker_code = f"""
import json, subprocess, sys, time
subprocess.Popen([sys.executable, '-c', {("import time,pathlib; time.sleep(3); pathlib.Path(%r).write_text('x')" % str(marker))!r}])
print(json.dumps({{'type': 'turn.completed', 'usage': {{'input_tokens': 50, 'cached_input_tokens': 0, 'output_tokens': 50}}}}), flush=True)
time.sleep(30)
"""
        completed = self.run_wrapper("codex", worker_code, extra_env={"TASKRAIL_MAX_TOKENS": "10"})
        self.assertEqual(completed.returncode, 3, completed.stderr)
        import time
        time.sleep(4.5)
        self.assertFalse(marker.exists(), "grandchild kept running after the budget stop")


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

    def test_receipts_use_one_convention_for_codex_and_claude(self) -> None:
        # Issue #4 item 5: the same logical usage (10 fresh, 90 cache read, 5 out) must give the same receipt and the
        # same resources.ingest_receipts row whichever CLI reported it.
        import importlib.util, tempfile, pathlib as pl
        spec = importlib.util.spec_from_file_location("usage_wrap", Path(__file__).resolve().parents[1] / "taskrail" / "usage_wrap.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        cx, cl = mod.UsageTracker("codex"), mod.UsageTracker("claude")
        cx.ingest(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 90, "output_tokens": 5}}), 0)
        cl.ingest(json.dumps({"type": "result", "usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 5}}), 0)
        a, b = cx.payload(), cl.payload()
        for k in ("tokens", "input", "cached", "output"):
            self.assertEqual(a[k], b[k], k)
        self.assertEqual(a["tokens"], 105)
        from taskrail import resources
        with tempfile.TemporaryDirectory() as d:
            for n, pay in (("a", a), ("b", b)):
                (pl.Path(d) / f"{n}.json").write_text(json.dumps(pay), encoding="utf-8")
            rows = resources.ingest_receipts({"accounts": {}}, {}, d, account="x")
        toks = [r["tokens"] if isinstance(r, dict) else r.tokens for r in rows]
        self.assertEqual(len(toks), 2)
        self.assertEqual(toks[0], toks[1])
        self.assertEqual(toks[0]["in"], 10)
        self.assertEqual(toks[0]["cr"], 90)


if __name__ == "__main__":
    unittest.main()
