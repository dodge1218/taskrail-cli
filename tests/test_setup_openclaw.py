"""taskrail setup-openclaw against a fake `openclaw` (works on Windows and Linux; no real OpenClaw, no network)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from taskrail import setup_openclaw as so

FAKE = r'''
import json, os, sys
state = os.environ["FAKE_STATE"]
a = sys.argv[1:]
with open(state + ".log", "a", encoding="utf-8") as f:
    f.write(json.dumps(a) + "\n")
db = json.load(open(state, encoding="utf-8")) if os.path.exists(state) else {}
i = a.index("mcp") if "mcp" in a else None
if i is not None and a[i + 1] == "show":
    if a[i + 2] in db:
        print('OpenClaw-managed MCP server "taskrail" (openclaw.json):\n' + json.dumps({**db[a[i + 2]], "env": {k: "__OPENCLAW_REDACTED__" for k in db[a[i + 2]].get("env", {})}}, indent=2)); sys.exit(0)
    print("not found", file=sys.stderr); sys.exit(1)
if i is not None and a[i + 1] == "add":
    db[a[i + 2]] = {"command": a[a.index("--command") + 1], "cwd": a[a.index("--cwd") + 1], "env": dict(a[n + 1].split("=", 1) for n, x in enumerate(a) if x == "--env")}
    json.dump(db, open(state, "w", encoding="utf-8")); print("added"); sys.exit(0)
if "config" in a and a[a.index("config") + 1] == "get":
    ws = os.environ.get("FAKE_WORKSPACE")
    if ws: print(ws); sys.exit(0)
    sys.exit(1)
sys.exit(3)
'''


class Args:
    def __init__(self, **kw):
        self.project = kw.get("project"); self.agent = kw.get("agent"); self.openclaw = kw.get("openclaw", "openclaw")
        self.workspace = kw.get("workspace"); self.yes = kw.get("yes", False)
        self.ask_before_worker = kw.get("ask_before_worker", False); self.check = kw.get("check", []); self.verify = kw.get("verify", False)
        self.worker_model = kw.get("worker_model")


class SetupOpenclawTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.d = Path(t.name).resolve()
        (self.d / "fake.py").write_text(FAKE, encoding="utf-8")
        if os.name == "nt":
            self.oc = self.d / "openclaw.cmd"
            self.oc.write_text(f'@echo off\r\n"{sys.executable}" "{self.d / "fake.py"}" %*\r\n', encoding="utf-8")
        else:
            self.oc = self.d / "openclaw"
            self.oc.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{self.d / "fake.py"}" "$@"\n', encoding="utf-8"); self.oc.chmod(0o755)
        self.state = self.d / "state.json"; self.ws = self.d / "ws"; self.project = self.d / "proj"; self.project.mkdir()
        self.old = {k: os.environ.get(k) for k in ("FAKE_STATE", "FAKE_WORKSPACE", "TASKRAIL_AUTH_DIR")}
        self.auth = self.d / "auth"; os.environ["TASKRAIL_AUTH_DIR"] = str(self.auth)
        os.environ["FAKE_STATE"] = str(self.state); os.environ["FAKE_WORKSPACE"] = str(self.ws)
        self.addCleanup(self._restore)
        self.exe = so.mcp_executable() or str(self.d / "taskrail-mcp")
        self._exe = so.mcp_executable
        so.mcp_executable = lambda: self.exe
        self.addCleanup(lambda: setattr(so, "mcp_executable", self._exe))

    def _restore(self):
        for k, v in self.old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    def go(self, **kw):
        kw.setdefault("project", str(self.project)); kw.setdefault("openclaw", f'"{self.oc}"' if os.name != "nt" else str(self.oc))
        buf = io.StringIO(); sc = kw.pop("selfcheck", lambda argv: (True, "verified")); inter = kw.pop("interactive", False)
        with contextlib.redirect_stdout(buf):
            rc = so.run(Args(**kw), selfcheck=sc, interactive=inter)
        return rc, buf.getvalue()

    def calls(self):
        p = Path(str(self.state) + ".log")
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def test_moved_folders_reach_the_server_openclaw_starts(self):  # OpenClaw passes a tool server only a few standard variables
        rc, out = self.go(yes=True)
        self.assertEqual(rc, 0, out)
        add = next(c for c in self.calls() if "add" in c)
        self.assertIn(f"TASKRAIL_AUTH_DIR={self.auth}", add)
        now = lambda: so.registered_state([str(self.oc)], self.exe, str(self.project))  # noqa: E731
        self.assertEqual(now(), "same")
        for moved in (str(self.d / "elsewhere"), ""):  # moved again, or back to the usual place: this registration does not fit
            os.environ["TASKRAIL_AUTH_DIR"] = moved
            self.assertEqual(now(), "different")

    def test_a_folder_whose_name_starts_the_same_is_another_project(self):
        longer = self.d / "proj2"; longer.mkdir()
        self.assertEqual(self.go(yes=True, project=str(longer))[0], 0)
        self.assertEqual(so.registered_state([str(self.oc)], self.exe, str(self.project)), "different")

    def test_plan_shown_and_nothing_changed_without_consent(self):
        rc, out = self.go()
        self.assertEqual(rc, 2)
        self.assertIn("does NOT approve other tool calls", out); self.assertIn(str(self.project), out)
        self.assertFalse(any("add" in c for c in self.calls())); self.assertFalse(self.state.exists()); self.assertFalse(self.ws.exists())

    def test_declined_changes_nothing(self):
        orig = __builtins__["input"] if isinstance(__builtins__, dict) else __builtins__.input
        import builtins
        builtins.input = lambda *_: "n"
        self.addCleanup(lambda: setattr(builtins, "input", orig))
        rc, _ = self.go(interactive=True)
        self.assertEqual(rc, 1); self.assertFalse(self.state.exists())

    def test_registers_with_exact_arguments_and_copies_skill(self):
        rc, out = self.go(yes=True)
        self.assertEqual(rc, 0, out)
        add = [c for c in self.calls() if "add" in c][0]
        self.assertEqual(add[add.index("mcp"):], ["mcp", "add", "taskrail", "--command", self.exe, "--cwd", str(self.project), *(x for k, v in so.server_env().items() for x in ("--env", f"{k}={v}"))])
        from taskrail import authorization
        self.assertIn(so.join_command(authorization.load(self.project)["worker"]), out)  # the user saw exactly what they approved
        skill = self.ws / "skills" / "taskrail" / "SKILL.md"
        self.assertEqual(skill.read_text(encoding="utf-8"), so.SKILL_SOURCE.read_text(encoding="utf-8"))
        self.assertIn("taskrail__*", out); self.assertIn("/taskrail", out); self.assertIn("Budget", out)

    def test_the_plan_becomes_an_enforced_permission_and_can_be_declined(self):
        from taskrail import authorization
        rc, out = self.go(yes=True, check=["python3 check.py"])
        self.assertEqual(rc, 0, out)
        rec = authorization.load(self.project)
        self.assertEqual(rec["worker"][1:], ["agent", "--agent", "main", "--json"]); self.assertEqual(rec["checks"], ["python3 check.py"])
        rc, out = self.go(yes=True, verify=True)
        self.assertEqual(rc, 0, out); self.assertIn("Ready.", out)
        authorization.grant(self.project, worker=rec["worker"], commands=["old"], checks=rec["checks"])
        rc, out = self.go(yes=True); self.assertIn("Allowed earlier and kept: old", out)
        rc, out = self.go(yes=True, ask_before_worker=True)
        self.assertEqual(rc, 0, out); self.assertIn("refuses a worker until you allow it", out)
        self.assertIsNone(authorization.load(self.project)["worker"]); self.assertEqual(authorization.load(self.project)["commands"], [])  # the earlier permission is gone, the check stays

    def test_the_worker_can_have_its_own_model(self):
        from taskrail import authorization
        for bad in ("--deliver", "a b", 'x"&calc', ""):
            rc, out = self.go(yes=True, worker_model=bad); self.assertEqual(rc, 1, bad); self.assertIn("Nothing was changed", out)
        rc, out = self.go(yes=True, worker_model="relay/small", ask_before_worker=True); self.assertEqual(rc, 1); self.assertFalse(self.auth.exists())
        rc, out = self.go(yes=True, worker_model="relay/small", check=["python3 check.py"]); self.assertEqual(rc, 0, out); self.assertIn("uses the model relay/small", out)
        self.assertEqual(authorization.load(self.project)["worker"][1:], ["agent", "--agent", "main", "--model", "relay/small", "--json"])
        rc, out = self.go(yes=True); self.assertEqual(authorization.load(self.project)["worker"][1:], ["agent", "--agent", "main", "--json"])

    def test_verify_reports_a_missing_integration_and_changes_nothing(self):
        rc, out = self.go(verify=True)
        self.assertEqual(rc, 1); self.assertIn("NOT ready", out); self.assertIn("[NO] OpenClaw starts this TaskRail", out); self.assertIn("without TaskRail", out)
        self.assertFalse(self.state.exists()); self.assertFalse(self.ws.exists()); self.assertFalse(self.auth.exists())

    def test_already_registered_same_is_left_alone(self):
        self.state.write_text(json.dumps({"taskrail": {"command": self.exe, "cwd": str(self.project), "env": so.server_env()}}), encoding="utf-8")
        rc, out = self.go(yes=True)
        self.assertEqual(rc, 0, out); self.assertIn("already registered exactly", out)
        self.assertFalse(any("add" in c for c in self.calls()))

    def test_already_registered_different_is_not_overwritten(self):
        self.state.write_text(json.dumps({"taskrail": {"command": "/other/taskrail-mcp", "cwd": str(self.project)}}), encoding="utf-8")
        rc, out = self.go(yes=True)
        self.assertEqual(rc, 1); self.assertIn("NOT overwritten", out); self.assertIn("mcp unset taskrail", out)
        self.assertFalse(any("add" in c for c in self.calls()))
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["taskrail"]["command"], "/other/taskrail-mcp")

    def test_different_existing_skill_not_overwritten(self):
        d = self.ws / "skills" / "taskrail"; d.mkdir(parents=True); (d / "SKILL.md").write_text("mine", encoding="utf-8")
        rc, out = self.go(yes=True)
        self.assertEqual(rc, 1); self.assertIn("NOT overwritten", out)
        self.assertEqual((d / "SKILL.md").read_text(encoding="utf-8"), "mine")

    def test_an_unchanged_earlier_skill_is_brought_up_to_date(self):
        import hashlib
        d = self.ws / "skills" / "taskrail"; d.mkdir(parents=True); (d / "SKILL.md").write_bytes(b"earlier\r\ntext\n")
        self.addCleanup(setattr, so, "EARLIER_SKILLS", so.EARLIER_SKILLS)
        self.assertNotIn(hashlib.sha256(so.SKILL_SOURCE.read_text(encoding="utf-8").encode("utf-8")).hexdigest(), so.EARLIER_SKILLS)
        so.EARLIER_SKILLS = {hashlib.sha256(b"earlier\ntext\n").hexdigest()}
        rc, out = self.go(yes=True)
        self.assertEqual(rc, 0, out); self.assertEqual((d / "SKILL.md").read_text(encoding="utf-8"), so.SKILL_SOURCE.read_text(encoding="utf-8"))

    def test_setup_does_not_write_back_what_was_withdrawn_meanwhile(self):
        from taskrail import authorization
        self.go(yes=True, check=["c"])
        with self.assertRaisesRegex(SystemExit, "changed while"):
            self.go(yes=True, selfcheck=lambda a: (authorization.path_for(self.project).unlink(), (True, "ok"))[1])
        self.assertFalse(authorization.path_for(self.project).exists())

    def test_limits_the_user_set_and_the_question_before_each_worker_survive(self):
        from taskrail import authorization
        self.go(yes=True, check=["c"]); rec = authorization.load(self.project)
        authorization.grant(self.project, worker=rec["worker"], checks=["c"], max_tokens=5000)
        self.go(yes=True); self.assertEqual(authorization.load(self.project)["max_tokens"], 5000)
        rc, out = self.go(yes=True, ask_before_worker=True); self.assertIn("holds for one start", out)
        rec = authorization.stored(self.project)[0]; self.assertTrue(rec["ask_each"]); self.assertEqual(rec["known_worker"][1:], ["agent", "--agent", "main", "--json"])
        self.assertIn("you are asked before every start", self.go(yes=True, verify=True)[1])

    def test_failed_self_check_registers_nothing(self):
        rc, out = self.go(yes=True, selfcheck=lambda argv: (False, "boom"))
        self.assertEqual(rc, 1); self.assertIn("Nothing was registered", out); self.assertFalse(self.state.exists())

    def test_missing_openclaw(self):
        rc, out = self.go(yes=True, openclaw="definitely-not-openclaw-xyz")
        self.assertEqual(rc, 1); self.assertIn("OpenClaw was not found", out)

    def test_missing_project(self):
        rc, out = self.go(yes=True, project=str(self.d / "nope"))
        self.assertEqual(rc, 1); self.assertIn("does not exist", out); self.assertFalse(self.state.exists())

    def test_real_self_check_against_this_install(self):
        # the server starts in another folder: name this checkout in full, or it is missing there, or another installed copy is tested
        from unittest import mock
        repo = str(Path(so.__file__).resolve().parents[1])
        with mock.patch.dict(os.environ, {"PYTHONPATH": repo}):
            ok, why = so.self_check([sys.executable, "-m", "taskrail.mcp_server"])
        self.assertTrue(ok, why)

    @unittest.skipIf(os.name == "nt", "a Windows virtualenv has no linked python")
    def test_finds_the_program_next_to_a_linked_virtualenv_python(self):
        from unittest import mock
        real = self.d / "usr"; venv = self.d / "venv"; real.mkdir(); venv.mkdir()
        (real / "python3").write_text("", encoding="utf-8"); (venv / "python3").symlink_to(real / "python3")
        (venv / "taskrail-mcp").write_text("", encoding="utf-8")
        with mock.patch.object(sys, "executable", str(venv / "python3")):
            self.assertEqual(self._exe(), str(venv / "taskrail-mcp"))


if __name__ == "__main__":
    unittest.main()
