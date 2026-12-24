"""An OpenClaw agent as a TaskRail worker: its tokens count against the task budget, and the caller can read them."""
import json, os, pathlib, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
RECORDED = ROOT / "examples/lanes/demo/demo2.openclaw_cli_result.json"  # a real `openclaw agent --json` result
PRINT = "import sys; sys.stdout.write(open(sys.argv[1], encoding='utf-8').read())"


class OpenClawWorker(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.d = pathlib.Path(t.name)

    def wrap(self, text, **env):
        (self.d / "out.txt").write_text(text, encoding="utf-8")
        u = self.d / "usage.json"
        u.unlink(missing_ok=True)
        r = subprocess.run([sys.executable, "-m", "taskrail.usage_wrap", "--format", "openclaw", "--", sys.executable, "-c", PRINT, str(self.d / "out.txt")],
                           env={**ENV, "TASKRAIL_USAGE_FILE": str(u), **env}, capture_output=True, text=True, encoding="utf-8", timeout=60)
        return r, (json.loads(u.read_text(encoding="utf-8")) if u.exists() else None)

    def test_a_recorded_result_is_counted_once_with_cache_reads(self):
        r, u = self.wrap(RECORDED.read_text(encoding="utf-8"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((u["tokens"], u["input"], u["cached"], u["output"]), (143077, 142241, 132663, 836))  # = the provider total

    def test_cache_writes_and_log_lines_before_the_document(self):
        doc = {"result": {"meta": {"agentMeta": {"usage": {"input": 10, "output": 5, "cacheRead": 100, "cacheWrite": 20, "total": 135}}}}}
        _, u = self.wrap("[plugins] loaded {x}\n{not json}\n" + json.dumps(doc, indent=1) + "\n")
        self.assertEqual((u["tokens"], u["cache_write"]), (135, 20))

    def test_no_readable_usage_is_unreported_not_free(self):
        for text in ("", "plain text", "{", '{"result": {"meta": {}}}', "[" * 5000, '{"result": null}', '{"ok": false, "error": "x"}'):
            self.assertIsNone(self.wrap(text)[1], text[:30])

    def test_the_task_budget_and_status_see_the_worker(self):
        def tr(*a):
            return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.d / "p", env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=60)
        (self.d / "p").mkdir()
        py = sys.executable.replace("\\", "/")
        (self.d / "p.py").write_text(PRINT, encoding="utf-8")
        tr("init")
        tr("new", "x", "--check-command", f'"{py}" -c pass', "--max-tokens", "100000", "--max-minutes", "1")
        tr("context", "--repo", ".")
        cmd = f'"{py}" -m taskrail.usage_wrap --format openclaw -- "{py}" "{(self.d / "p.py").as_posix()}" "{RECORDED.as_posix()}"'
        self.assertIn("for this task so far: 143077 of 100000", tr("run", "--adapter", "shell", "--command", cmd).stdout)
        self.assertIn("worker tokens reported: 143077 of 100000", tr("status").stdout)
        again = tr("run", "--adapter", "shell", "--command", cmd)
        self.assertEqual(again.returncode, 2, again.stdout)
        self.assertIn("token budget exhausted", again.stdout + again.stderr)

    def test_review_says_why_a_check_failed_and_does_not_claim_zero_changes_without_git(self):
        def tr(*a):
            return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.d / "p", env={**ENV, "GIT_CEILING_DIRECTORIES": str(self.d)},
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
        (self.d / "p").mkdir()
        (self.d / "c.py").write_text("import sys; sys.exit('accepted bad input A1,0')", encoding="utf-8")
        tr("init")
        tr("new", "x", "--check-command", f'"{sys.executable}" "{self.d / "c.py"}"'.replace("\\", "/"), "--max-minutes", "1")
        tr("context", "--repo", ".")
        tr("run", "--dry")
        self.assertIn("verification: none", tr("status").stdout)
        self.assertNotIn("Verification: verified", tr("proof", "--check-acceptance").stdout)
        self.assertRegex(tr("status").stdout, r"(?m)^verification: (failed|inconclusive)")
        from taskrail import authorization
        with mock.patch.dict(os.environ, {"TASKRAIL_AUTH_DIR": str(self.d / "auth")}):
            authorization.grant(self.d / "p", checks=[f'"{sys.executable}" "{self.d / "c.py"}"'.replace("\\", "/")])
        r = subprocess.run([sys.executable, "-m", "taskrail.mcp_server"], cwd=self.d / "p", env={**ENV, "TASKRAIL_AUTH_DIR": str(self.d / "auth")}, capture_output=True, text=True, encoding="utf-8", timeout=60,
                           input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "taskrail_proof", "arguments": {}}}) + "\n")
        text = json.loads(r.stdout.splitlines()[-1])["result"]["content"][0]["text"]
        self.assertEqual("call taskrail_run again on this same task" in text, "Verification: failed" in text, text)
        tr("run", "--dry")
        self.assertIn("verification: none for the latest run", tr("status").stdout)
        out = tr("review").stdout
        self.assertIn("accepted bad input A1,0", out)
        self.assertIn("changed_files: unknown", out)

    def test_the_server_tells_a_client_where_the_work_happens_and_its_wrapper_command_works(self):
        import re, shlex
        from taskrail import mcp_server
        text = mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["instructions"]
        self.assertIn("a file missing there proves nothing", text)
        self.assertIn("Only a person can approve", text)
        cmd = shlex.split(re.search(r"`([^`]+?) --format", text).group(1))
        r = subprocess.run([*cmd, "--help"], env=ENV, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("openclaw", r.stdout)

    def test_a_correction_gets_every_earlier_failure_and_a_verified_result_is_not_oversold(self):
        (self.d / "p").mkdir()
        (self.d / "c.py").write_text("import sys, pathlib; n = pathlib.Path('n.txt').read_text(); sys.exit(0 if n == '3' else 'case ' + n + ' is wrong')", encoding="utf-8")
        from taskrail import authorization
        with mock.patch.dict(os.environ, {"TASKRAIL_AUTH_DIR": str(self.d / "auth")}):
            authorization.grant(self.d / "p", checks=[f'"{sys.executable}" "{self.d / "c.py"}"'.replace("\\", "/")])

        def tr(*a):
            return subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.d / "p", env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=60)

        def proof():
            r = subprocess.run([sys.executable, "-m", "taskrail.mcp_server"], cwd=self.d / "p", env={**ENV, "TASKRAIL_AUTH_DIR": str(self.d / "auth")}, capture_output=True, text=True, encoding="utf-8", timeout=60,
                               input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "taskrail_proof", "arguments": {}}}) + "\n")
            return json.loads(r.stdout.splitlines()[-1])["result"]["content"][0]["text"]
        tr("init")
        tr("new", "x", "--check-command", f'"{sys.executable}" "{self.d / "c.py"}"'.replace("\\", "/"), "--max-minutes", "1")
        tr("context", "--repo", ".")
        for n in "123":
            (self.d / "p" / "n.txt").write_text(n)
            tr("run", "--adapter", "shell", "--command", f'"{sys.executable}" -c pass'.replace("\\", "/"))
            text = proof()
            if n == "1":
                self.assertNotIn("Failed earlier", text)
            if n == "2":
                self.assertIn("case 2 is wrong", text)
                self.assertRegex(text, "Failed earlier on this task, must stay fixed: .*case 1 is wrong")
        self.assertIn("Verification: verified", text)
        self.assertNotIn("Failed earlier", text)
        self.assertIn("nothing beyond that check was verified", text)


if __name__ == "__main__":
    unittest.main()
