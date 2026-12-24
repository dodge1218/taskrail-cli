from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


class TaskRailMcpServerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(REPO_ROOT)
        self.server = subprocess.Popen(
            [sys.executable, "-m", "taskrail.mcp_server"],
            cwd=self.workdir,
            env=self.env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def tearDown(self) -> None:
        if self.server.poll() is None:
            self.server.terminate()
            try:
                self.server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait(timeout=5)
        for pipe in (self.server.stdin, self.server.stdout, self.server.stderr):
            if pipe is not None:
                pipe.close()
        self.tmp.cleanup()

    def run_cli(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            [sys.executable, "-m", "taskrail.cli", *args],
            cwd=self.workdir,
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )
        if check and completed.returncode != 0:
            self.fail(
                f"taskrail {' '.join(args)} failed with {completed.returncode}\n"
                f"stdout:\n{completed.stdout}\n"
                f"stderr:\n{completed.stderr}"
            )
        return completed

    def send(self, payload: dict) -> None:
        assert self.server.stdin is not None
        self.server.stdin.write(json.dumps(payload) + "\n")
        self.server.stdin.flush()

    def read_response(self, timeout: float = 5.0) -> dict:
        assert self.server.stdout is not None
        result_queue: queue.Queue[str] = queue.Queue()

        def _reader() -> None:
            result_queue.put(self.server.stdout.readline())

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()
        try:
            line = result_queue.get(timeout=timeout)
        except queue.Empty:
            self.fail(f"Timed out waiting for MCP response; server poll={self.server.poll()}")
        if line == "":
            stderr = ""
            if self.server.stderr is not None and self.server.poll() is not None:
                stderr = self.server.stderr.read()
            self.fail(f"MCP server exited before replying. rc={self.server.poll()} stderr={stderr}")
        return json.loads(line)

    def request(self, request_id: int, method: str, params: dict | None = None) -> dict:
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        self.send(payload)
        response = self.read_response()
        self.assertEqual(response["id"], request_id)
        return response

    def test_initialize_list_tools_and_call_tools(self) -> None:
        initialize = self.request(1, "initialize", {"clientInfo": {"name": "test", "version": "0"}})
        self.assertEqual(initialize["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(initialize["result"]["capabilities"], {"tools": {}})
        self.assertEqual(initialize["result"]["serverInfo"]["name"], "taskrail")
        self.assertEqual(initialize["result"]["serverInfo"]["version"], "0.2.2")

        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        tools = self.request(2, "tools/list")
        names = {tool["name"] for tool in tools["result"]["tools"]}
        self.assertEqual(
            names,
            {
                "taskrail_do",
                "taskrail_init",
                "taskrail_status",
                "taskrail_tasks",
                "taskrail_new",
                "taskrail_use",
                "taskrail_context",
                "taskrail_run",
                "taskrail_permission",
                "taskrail_proof",
                "taskrail_review",
                "taskrail_gate",
                "taskrail_stats",
            },
        )
        self.assertNotIn("taskrail_approve", names)

        self.run_cli("init", "--name", "t")

        new_response = self.request(
            3,
            "tools/call",
            {
                "name": "taskrail_new",
                "arguments": {
                    "goal": "demo",
                    "check_command": ["echo demo"],
                    "max_tokens": 123,
                    "max_minutes": 2,
                    "agent_command": "dry-run",
                    "allow": ["."],
                },
            },
        )
        self.assertFalse(new_response["result"]["isError"])
        self.assertEqual(new_response["result"]["content"][0]["type"], "text")
        self.assertIn("Wrote", new_response["result"]["content"][0]["text"])

        status_response = self.request(4, "tools/call", {"name": "taskrail_status", "arguments": {}})
        self.assertFalse(status_response["result"]["isError"])
        self.assertIn("project: t", status_response["result"]["content"][0]["text"])
        self.assertIn("task:", status_response["result"]["content"][0]["text"])

        unknown = self.request(5, "does/not/exist")
        self.assertEqual(unknown["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()


class NegotiationTests(unittest.TestCase):
    def test_version_negotiation_follows_the_lifecycle_rules(self):
        from taskrail import mcp_server as m
        ask = lambda v: m.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": v}})["protocolVersion"]
        for v in m.SUPPORTED_VERSIONS:
            self.assertEqual(ask(v), v)  # a supported version is echoed
        self.assertEqual(ask("1999-01-01"), m.PROTOCOL_VERSION)  # an unknown one gets the newest supported
        self.assertEqual(m.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["protocolVersion"], m.PROTOCOL_VERSION)


class TaskIdValidation(unittest.TestCase):
    """Independent review item 7: the MCP interface applies the same task-id grammar as the CLI."""

    def test_traversal_ids_are_rejected_before_any_cli_call(self):
        from taskrail import mcp_server as m
        for bad in ["../../x", "a/b", "..", "", "a\\b"]:
            with self.assertRaises(ValueError):
                m.build_cli_args("taskrail_use", {"task_id": bad})
        self.assertEqual(m.build_cli_args("taskrail_use", {"task_id": "task-123"}), ["tasks", "use", "--", "task-123"])
