"""Windows: a CLI installed with npm (OpenClaw, Codex, Claude) is a .cmd file. Its arguments must arrive as they were given, not as cmd.exe reads them."""
import json, os, shutil, subprocess, sys, unittest
from unittest import mock

from taskrail import boundary
from tests.test_authorization import RUN, Base

# what npm's cmd-shim writes
SHIM = ('@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\nCALL :find_dp0\r\n\r\nIF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n'
        ') ELSE (\r\n  SET "_prog=node"\r\n  SET PATHEXT=%PATHEXT:;.JS;=;%\r\n)\r\n\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\\node_modules\\agent\\agent.mjs" %*\r\n')
AGENT = "import {writeFileSync} from 'node:fs'; if (process.argv[3] === 'archive') { console.log(JSON.stringify({results: [{key: process.argv[4], ok: true}]})); process.exit(0); } writeFileSync('args.json', JSON.stringify(process.argv.slice(2))); writeFileSync('worker.txt', 'x');\n"
TEXT = 'First line, 100% & "quoted" <b> | ^ !PATH! %PATH%\nsecond line: C:\\a b\\ and Zürich\n'


@unittest.skipUnless(os.name == "nt", "npm writes .cmd files only on Windows")
class NpmShim(Base):
    def setUp(self):
        super().setUp()
        self.npm = self.d / "npm Zürich"
        (self.npm / "node_modules" / "agent").mkdir(parents=True)
        self.script = self.npm / "node_modules" / "agent" / "agent.mjs"; self.script.write_text(AGENT, encoding="utf-8")
        self.shim = self.npm / "agent.cmd"; self.shim.write_bytes(SHIM.encode())

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_the_approved_worker_gets_its_instructions_unchanged(self):
        self.grant(worker=[str(self.shim), "agent", "--json"])
        out = self.mcp(*self.task(), ("run", {**RUN[1], "instructions": TEXT}), ("proof", {}))
        self.assertFalse(out[3][0], out[3]); self.assertIn("Verification: verified", out[4][1])
        got = json.loads((self.p / "args.json").read_text(encoding="utf-8"))
        self.assertEqual(got[:2] + got[-2:], ["agent", "--json", "-m", TEXT])
        self.script.write_text(AGENT + "// changed\n", encoding="utf-8")
        r = self.mcp(*self.task(), RUN)[3]; self.assertTrue(r[0]); self.assertIn("changed since", r[1])  # the program itself is pinned, not only the .cmd

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_usage_wrap_passes_the_prompt_unchanged(self):
        subprocess.run([sys.executable, "-m", "taskrail.usage_wrap", "--format", "claude", "--", str(self.shim), "-p", TEXT], cwd=self.p, env=self.env, capture_output=True, timeout=60)
        self.assertEqual(json.loads((self.p / "args.json").read_text(encoding="utf-8")), ["-p", TEXT])

    def test_only_a_plain_npm_file_is_replaced(self):
        (self.npm / "node.exe").write_bytes(b"")
        self.assertEqual(boundary.without_shim([str(self.shim), "x"]), [str(self.npm / "node.exe"), str(self.script), "x"])
        for text in ("@echo off\r\nset KEY=1\r\nother.exe %*\r\n", SHIM.replace("agent.mjs", "gone.mjs"), SHIM + '"%dp0%\\second.js" %*\r\n', SHIM.replace('"%_prog%"  ', '"%_prog%" --no-warnings '),
                     SHIM.replace("SETLOCAL\r\n", "SETLOCAL\r\nSET KEY=1\r\n"), SHIM.replace("@ECHO off\r\n", "@ECHO off\r\nEXIT /b\r\n"), "@echo off\r\nrem " + SHIM.splitlines()[-1] + "\r\nother.exe %*\r\n"):
            self.shim.write_bytes(text.encode())
            self.assertEqual(boundary.without_shim([str(self.shim), "x"]), [str(self.shim), "x"])
        self.assertEqual(boundary.without_shim([sys.executable, "x"]), [sys.executable, "x"])


# an older npm file: not recognised line for line, so cmd.exe runs it
OLD = ('@IF EXIST "%~dp0\\node.exe" (\r\n  "%~dp0\\node.exe"  "%~dp0\\node_modules\\agent\\agent.mjs" %*\r\n) ELSE (\r\n  @SETLOCAL\r\n  @SET PATHEXT=%PATHEXT:;.JS;=;%\r\n'
       '  node  "%~dp0\\node_modules\\agent\\agent.mjs" %*\r\n)\r\n')


@unittest.skipUnless(os.name == "nt", "cmd.exe")
class UnknownBatchFile(NpmShim):
    test_the_approved_worker_gets_its_instructions_unchanged = test_usage_wrap_passes_the_prompt_unchanged = test_only_a_plain_npm_file_is_replaced = None

    def setUp(self):
        super().setUp()
        self.shim.write_bytes(OLD.encode())

    def wrap(self, *a):
        (self.p / "args.json").unlink(missing_ok=True)
        r = subprocess.run([sys.executable, "-m", "taskrail.usage_wrap", "--format", "claude", "--", str(self.shim), *a], cwd=self.p, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        f = self.p / "args.json"
        return r, json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_usage_wrap_refuses_what_cmd_would_interpret_and_starts_the_rest(self):
        for bad in ("C:\\work\\A&B", "C:\\work\\A(1)", "100%", "two\nlines", 'a "b&c" d', "x>out.txt"):
            r, got = self.wrap("--cwd", bad)
            self.assertIsNone(got, bad); self.assertEqual(r.returncode, 2, (bad, r.stderr))
            self.assertIn("Nothing was started", r.stderr); self.assertIn(str(self.script), r.stderr)
        self.assertFalse((self.p / "out.txt").exists())
        good = ["C:\\work\\A & B (x86)", "Zürich", "", 'say "hi" now', "C:\\a b\\", "a=b;c,d"]
        self.assertEqual(self.wrap(*good)[1], good)

    def test_the_worker_a_lane_and_run_tree_follow_the_same_rule(self):
        from taskrail import authorization, routing, shell
        self.grant(worker=[str(self.shim), "agent"])
        with self.assertRaisesRegex(SystemExit, "Nothing was started"):
            authorization.worker_argv(self.p, "A&B")
        self.assertEqual(authorization.worker_argv(self.p, "do A (B), then C")[-1], "do A (B), then C")
        with self.assertRaisesRegex(OSError, "Nothing was started"):
            shell.run_tree([str(self.shim), "A&B"], cwd=self.p)
        log = self.d / "spend.jsonl"
        with self.assertRaisesRegex(OverflowError, "Nothing was started"):
            routing.run_cli({"accounts": {"x": {"cmd": [str(self.shim), "A&B"]}}}, "x", "t", self.p, log, "l", self.d)
        self.assertFalse(log.exists())  # no reservation for a request that cannot start

    def test_setup_refuses_a_project_path_before_it_changes_anything(self):
        import contextlib, io
        from tests.test_setup_openclaw import Args
        from taskrail import setup_openclaw as so
        proj = self.d / "A&B"; proj.mkdir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(so, "mcp_executable", lambda: str(self.d / "taskrail-mcp.exe")):
            rc = so.run(Args(project=str(proj), openclaw=f'"{self.shim}"', workspace=str(self.d / "ws"), yes=True), selfcheck=lambda argv: self.fail("went on"))
        self.assertEqual(rc, 1, out.getvalue()); self.assertIn("Nothing was changed", out.getvalue()); self.assertIn(str(self.script), out.getvalue())
        self.assertFalse((self.p / "args.json").exists())
