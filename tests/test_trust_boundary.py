"""Trust boundary regression tests: what a launched process may inherit, who may approve, what an approval covers,
what the budget believes, and what outlives a run.

Every credential in this file is synthetic (the literal strings below); nothing here talks to a network.
Each class states the property it protects. The tests drive the real CLI in a temporary workspace wherever the
property is about the CLI, so they keep holding when the internals are rearranged.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from taskrail import boundary, ledgerio, mcp_server, profiles, routing, verify  # noqa: E402
from taskrail.router import Agent  # noqa: E402
from taskrail.shell import find_bash, run_tree  # noqa: E402

PY = sys.executable.replace("\\", "/")
SYNTHETIC_KEY = "SYNTHETIC-SEAL-KEY-not-a-real-secret-0001"
SYNTHETIC_API_KEY = "SYNTHETIC-PROVIDER-KEY-not-real-0002"
OWNER_VARS = ("TASKRAIL_SEAL_KEY", "TASKRAIL_SEAL_KEY_FILE", "TASKRAIL_SEAL_DIR", "TASKRAIL_CONTEXT", "TASKRAIL_SCRUB_ENV",
              "TASKRAIL_ENV_KEEP", "TASKRAIL_KEEP_BACKGROUND", "TASKRAIL_BIND_MAX_FILES", "TASKRAIL_BIND_MAX_MB")

DUMP_ENV = (
    "import json, os, sys\n"
    "names = ['TASKRAIL_SEAL_KEY', 'TASKRAIL_SEAL_KEY_FILE', 'TASKRAIL_SEAL_DIR', 'TASKRAIL_CONTEXT', 'SYNTH_API_KEY', 'PLAIN_SETTING']\n"
    "open(sys.argv[1], 'w').write(json.dumps({n: os.environ.get(n) for n in names}))\n"
)


class Workspace(unittest.TestCase):
    """A temporary project plus an 'owner' environment that holds the signing key and seal directory."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        base = pathlib.Path(self._tmp.name).resolve()
        self.work = base / "work"
        self.work.mkdir()
        self.seal = base / "owner-seal"  # outside the workspace: the worker's side never learns this path
        self.out = base / "out"
        self.out.mkdir()
        clean = {k: v for k, v in os.environ.items() if k.upper() not in OWNER_VARS}
        clean["PYTHONPATH"] = str(REPO)
        clean["PYTHONIOENCODING"] = "utf-8"
        self.plain = clean                                   # a shell with no TaskRail authority configured
        self.owner = {**clean, "TASKRAIL_SEAL_KEY": SYNTHETIC_KEY, "TASKRAIL_SEAL_DIR": str(self.seal)}

    def cli(self, *args: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, "-m", "taskrail.cli", *args], cwd=self.work, env=env or self.plain,
                              text=True, capture_output=True, encoding="utf-8", errors="replace")
        if check and done.returncode != 0:
            self.fail(f"taskrail {' '.join(args)} exited {done.returncode}\nstdout:\n{done.stdout}\nstderr:\n{done.stderr}")
        return done

    def script(self, name: str, body: str) -> str:
        """Write a helper script OUTSIDE the workspace and return a shell command that runs it."""
        path = self.out / name
        path.write_text(body, encoding="utf-8")
        return f'"{PY}" "{path.as_posix()}"'

    def new_task(self, *extra: str, env: dict | None = None, check_cmd: str | None = None) -> str:
        self.cli("init", "--name", "t", env=env)
        ok = check_cmd or self.script("ok.py", "raise SystemExit(0)\n")
        self.cli("new", "write hello", "--check-command", ok, "--max-minutes", "1", *extra, env=env)
        self.cli("context", "--repo", ".", env=env)
        return (self.work / ".taskrail" / "active-task").read_text(encoding="utf-8").strip()

    def state(self, *parts: str) -> pathlib.Path:
        return self.work.joinpath(".taskrail", *parts)

    def task_json(self, tid: str) -> dict:
        return json.loads(self.state("tasks", f"{tid}.json").read_text(encoding="utf-8"))


# =====================================================================================================================
class SigningCredentialIsolation(Workspace):
    """The signing key and seal directory never reach a process TaskRail launches, on any execution path."""

    def assert_isolated(self, dump: pathlib.Path, role: str) -> dict:
        seen = json.loads(dump.read_text(encoding="utf-8"))
        self.assertIsNone(seen["TASKRAIL_SEAL_KEY"], f"{role} was handed the signing key")
        self.assertIsNone(seen["TASKRAIL_SEAL_KEY_FILE"], f"{role} was handed the key file path")
        self.assertIsNone(seen["TASKRAIL_SEAL_DIR"], f"{role} was handed the seal directory")
        self.assertEqual(seen["TASKRAIL_CONTEXT"], role)
        return seen

    def test_worker_launched_by_run_gets_no_signing_material(self):
        self.new_task(env=self.owner)
        dump = self.out / "worker-env.json"
        worker = self.script("dump.py", DUMP_ENV) + f' "{dump.as_posix()}"'
        env = {**self.owner, "TASKRAIL_SEAL_KEY_FILE": str(self.out / "keyfile"), "PLAIN_SETTING": "kept"}
        self.cli("run", "--adapter", "shell", "--command", worker, env=env)
        seen = self.assert_isolated(dump, "worker")
        self.assertEqual(seen["PLAIN_SETTING"], "kept")  # ordinary settings still pass through

    def test_acceptance_check_gets_no_signing_material(self):
        dump = self.out / "check-env.json"
        check = self.script("dump.py", DUMP_ENV) + f' "{dump.as_posix()}"'
        self.new_task(env=self.owner, check_cmd=check)
        self.cli("run", "--dry", env=self.owner)
        self.cli("proof", "--check-acceptance", env=self.owner)
        self.assert_isolated(dump, "check")

    def test_tests_profile_command_gets_no_signing_material(self):
        dump = self.out / "profile-env.json"
        cmd = self.script("dump.py", DUMP_ENV) + f' "{dump.as_posix()}"'
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": SYNTHETIC_KEY, "TASKRAIL_SEAL_DIR": str(self.seal)}):
            profiles.run(self.work, {"profile": "tests", "args": {"command": cmd}})
        self.assert_isolated(dump, "check")

    def test_notification_hook_gets_no_signing_material(self):
        dump = self.out / "hook-env.json"
        hook = self.script("dump.py", DUMP_ENV) + f' "{dump.as_posix()}"'
        self.new_task(env=self.owner)
        self.cli("notifications", "add", "local", "--command", hook, "--enable", env=self.owner)
        self.cli("policy", "set", "--allow-outbound-notifications", env=self.owner)
        self.cli("notifications", "emit", env=self.owner)
        self.assert_isolated(dump, "hook")

    @unittest.skipUnless(find_bash(), "needs bash")
    def test_model_chosen_command_gets_no_signing_material_and_no_provider_keys(self):
        stub = types.SimpleNamespace(root=self.work)
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": SYNTHETIC_KEY, "TASKRAIL_SEAL_DIR": str(self.seal),
                                          "SYNTH_API_KEY": SYNTHETIC_API_KEY, "PLAIN_SETTING": "kept"}):
            rc, out, err = Agent._exec(stub, "env", 30)
            self.assertEqual(rc, 0, err)
            self.assertNotIn(SYNTHETIC_KEY, out)
            self.assertNotIn(str(self.seal), out)
            self.assertNotIn(SYNTHETIC_API_KEY, out)   # provider keys do not reach commands a model chose
            self.assertIn("PLAIN_SETTING=kept", out)
            self.assertIn("TASKRAIL_CONTEXT=tool", out)
            with mock.patch.dict(os.environ, {"TASKRAIL_ENV_KEEP": "SYNTH_API_KEY,TASKRAIL_SEAL_KEY"}):
                rc, out, err = Agent._exec(stub, "env", 30)
            self.assertIn(SYNTHETIC_API_KEY, out)      # a named exemption is honoured for ordinary secrets...
            self.assertNotIn(SYNTHETIC_KEY, out)       # ...and can never exempt the signing key

    def test_subscription_lane_env_drops_signing_material_even_if_env_keep_lists_it(self):
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": SYNTHETIC_KEY, "TASKRAIL_SEAL_DIR": str(self.seal), "TASKRAIL_SEAL_KEY_FILE": "x"}):
            env = routing.clean_env({"env_keep": ["TASKRAIL_SEAL_KEY", "TASKRAIL_SEAL_DIR"], "env_set": {"TASKRAIL_SEAL_KEY": "smuggled"}})
        self.assertEqual({k for k in env if k.upper().startswith("TASKRAIL_SEAL")}, set())
        self.assertEqual(env["TASKRAIL_CONTEXT"], "worker")

    def test_child_env_removes_signing_material_for_every_role_and_spelling(self):
        base = {"Taskrail_Seal_Key": SYNTHETIC_KEY, "TASKRAIL_SEAL_DIR": "d", "taskrail_seal_key_file": "f", "SYNTH_API_KEY": SYNTHETIC_API_KEY, "HOME": "h"}
        for role in boundary.ROLES:
            env = boundary.child_env(role, base, extra={"TASKRAIL_SEAL_KEY": "smuggled", "ADDED": "1"})
            self.assertEqual([k for k in env if "SEAL" in k.upper()], [], role)
            self.assertEqual(env["TASKRAIL_CONTEXT"], role)
            self.assertEqual(env["ADDED"], "1")
            self.assertEqual("SYNTH_API_KEY" in env, role != "tool", role)
        self.assertNotIn("SYNTH_API_KEY", boundary.child_env("worker", {**base, "TASKRAIL_SCRUB_ENV": "1"}))
        with self.assertRaises(ValueError):
            boundary.child_env("owner", base)

    def test_no_launch_site_passes_the_raw_environment(self):
        """A new launch site must go through boundary.child_env. This reads the source: it fails when a launch of
        worker-influenced code is added with env=os.environ, a bare copy of it, or no env at all in the known files."""
        pkg = REPO / "taskrail"
        # acceptance checks, profile commands and hooks reach the boundary through shell.run_check, which applies child_env(role)
        for name, needle in (("cli.py", "boundary.child_env(\"worker\""), ("cli.py", "run_check("), ("cli.py", "role=\"hook\""),
                             ("shell.py", "boundary.child_env(role"), ("profiles.py", "run_check("), ("router.py", "boundary.child_env(\"tool\""),
                             ("routing.py", "boundary.child_env(\"worker\""), ("bounded.py", "boundary.child_env(\"tool\""),
                             ("usage_wrap.py", "boundary.child_env(\"worker\""), ("zen.py", "boundary.child_env(\"check\")"),
                             ("codexpro.py", "boundary.child_env(\"worker\""), ("onboard.py", "boundary.child_env(\"worker\"")):
            self.assertIn(needle, (pkg / name).read_text(encoding="utf-8"), f"{name} no longer routes a launch through the boundary")
        for name in ("cli.py", "profiles.py", "router.py", "onboard.py"):
            text = (pkg / name).read_text(encoding="utf-8")
            self.assertNotIn("dict(os.environ)", text, name)
            self.assertNotIn("env=os.environ", text, name)

    def test_key_file_is_read_and_a_broken_key_file_is_an_error_not_unsigned(self):
        keyfile = self.out / "seal.key"
        keyfile.write_text(SYNTHETIC_KEY + "\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY_FILE": str(keyfile)}):
            os.environ.pop("TASKRAIL_SEAL_KEY", None)
            self.assertEqual(verify._key(), SYNTHETIC_KEY.encode())
            self.assertEqual(verify.trust_level(), "signed")
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY_FILE": str(self.out / "missing.key")}):
            os.environ.pop("TASKRAIL_SEAL_KEY", None)
            with self.assertRaises(SystemExit):
                verify._key()


# =====================================================================================================================
class ApprovalAuthority(Workspace):
    """Only a human decision made outside TaskRail's launched contexts counts, and with a key only a key holder's does."""

    def verified_task(self, env: dict, *extra: str) -> str:
        tid = self.new_task(*extra, env=env)
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        self.cli("run", "--dry", env=env)
        self.cli("proof", "--check-acceptance", "--strict", env=env)
        return tid

    def test_human_decisions_refuse_inside_every_launched_context(self):
        tid = self.verified_task(self.plain)
        for role in boundary.ROLES:
            marked = {**self.plain, "TASKRAIL_CONTEXT": role}
            for args in (("approve", "--by", "the-owner"), ("approve", "--accept-unverified", "--note", "trust me"),
                         ("verify", "attest", "--level", "L4", "--verdict", "pass", "--by", "the-owner"), ("contract", "freeze")):
                done = self.cli(*args, env=marked, check=False)
                self.assertNotEqual(done.returncode, 0, (role, args))
                self.assertIn("Refused", done.stderr, (role, args))
        self.assertIsNone(verify.load_approval(self.state(), tid))
        self.assertNotEqual(self.cli("gate", "publish", check=False).returncode, 0)

    def test_mcp_client_cannot_approve_its_own_work_through_taskrail_run(self):
        """Replays the reported path using only MCP tools: a trivial check, a worker that does nothing, then
        `taskrail approve` passed to taskrail_run as the worker command."""
        ok = self.script("ok.py", "raise SystemExit(0)\n")
        approve = f'"{PY}" -m taskrail.cli approve --by the-owner'
        with mock.patch.object(mcp_server, "WORKDIR", str(self.work)), mock.patch.dict(os.environ, {**self.plain, "TASKRAIL_AUTH_DIR": str(self.work.parent / "auth")}, clear=True):
            from taskrail import authorization
            authorization.grant(self.work, commands=[ok, approve], checks=[ok])  # even a user who allowed this command gave no approval authority
            call = mcp_server.run_tool
            self.assertFalse(call("taskrail_init", {})["isError"])
            self.assertFalse(call("taskrail_new", {"goal": "nothing", "check_command": [ok], "max_minutes": 1})["isError"])
            self.assertFalse(call("taskrail_context", {"repo": "."})["isError"])
            self.assertFalse(call("taskrail_run", {"dry": False, "adapter": "shell", "command": ok})["isError"])
            self.assertIn("Verification: verified", call("taskrail_proof", {})["content"][0]["text"])
            call("taskrail_run", {"dry": False, "adapter": "shell", "command": approve})
            gate = call("taskrail_gate", {"action": "publish"})
        self.assertTrue(gate["isError"], gate)
        self.assertIn("Blocked publish", gate["content"][0]["text"])
        tid = (self.work / ".taskrail" / "active-task").read_text(encoding="utf-8").strip()
        self.assertIsNone(verify.load_approval(self.state(), tid))
        runs = sorted(self.state("task-artifacts", tid, "artifacts").glob("run-*/stderr.txt"))
        self.assertIn("Refused", runs[-1].read_text(encoding="utf-8"))

    def test_worker_that_clears_the_marker_still_cannot_satisfy_a_key_holders_gate(self):
        """The marker and the lock on a running task are guards, not isolation: a worker can clear both. What stops that worker is that it has no key."""
        tid = self.verified_task(self.owner)
        cheat = self.script("cheat.py", (
            "import os, subprocess, sys\n"
            "env = {k: v for k, v in os.environ.items() if k != 'TASKRAIL_CONTEXT'}\n"
            "code = 'import contextlib, sys; from taskrail import cli, writers; writers.task_lock = lambda *a, **k: contextlib.nullcontext(); sys.exit(cli.main(sys.argv[1:]))'\n"
            "sys.exit(subprocess.run([sys.executable, '-c', code, 'approve', '--by', 'the-owner', '--accept-unverified', '--note', 'looks fine to me'], env=env).returncode)\n"))
        self.cli("run", "--adapter", "shell", "--command", cheat, env=self.owner, check=False)
        forged = verify.load_approval(self.state(), tid)
        self.assertIsNotNone(forged, "the hostile worker should have managed to write an (unsigned) approval")
        self.assertNotIn("hmac", forged)
        gate = self.cli("gate", "publish", env=self.owner, check=False)
        self.assertNotEqual(gate.returncode, 0)
        self.assertIn("Blocked publish", gate.stderr)

    def test_signed_approval_passes_and_reports_trust(self):
        tid = self.verified_task(self.owner, "--deliverable", "hello.txt")
        self.cli("approve", "--by", "owner", env=self.owner)
        rec = verify.load_approval(self.state(), tid)
        self.assertEqual((rec["trust"], rec["made_in"], rec["accepted_unverified"]), ("sealed+signed", "direct", False))
        self.assertIn("hmac", rec)
        gate = self.cli("gate", "publish", env=self.owner)
        self.assertIn("sealed+signed", gate.stdout)
        self.assertIn(tid, gate.stdout)
        unsigned_view = self.cli("gate", "publish", env=self.plain, check=False)   # the same state seen without the key: publish is refused
        self.assertNotEqual(unsigned_view.returncode, 0)
        self.assertIn("No signing key is configured", unsigned_view.stderr)
        self.assertIn("cannot tell a forged approval", self.cli("gate", "merge", env=self.plain).stderr)   # merge passes, but says so


# =====================================================================================================================
class ApprovalIntegrity(Workspace):
    """A gate that holds the key and seal directory accepts no approval it did not make, for no task but the real one."""

    def failed_task(self) -> str:
        tid = self.new_task(env=self.owner, check_cmd=self.script("no.py", "raise SystemExit(1)\n"))
        self.cli("run", "--dry", env=self.owner)
        self.cli("proof", "--check-acceptance", env=self.owner)
        return tid

    def approved_task(self) -> str:
        tid = self.new_task("--deliverable", "hello.txt", env=self.owner)
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        self.cli("run", "--dry", env=self.owner)
        self.cli("proof", "--check-acceptance", "--strict", env=self.owner)
        self.cli("approve", "--by", "owner", env=self.owner)
        self.cli("gate", "publish", env=self.owner)
        return tid

    def assert_blocked(self, *why: str) -> str:
        gate = self.cli("gate", "publish", env=self.owner, check=False)
        self.assertNotEqual(gate.returncode, 0, gate.stdout)
        self.assertIn("Blocked publish", gate.stderr)
        for w in why:
            self.assertIn(w, gate.stderr)
        return gate.stderr

    def test_forged_proof_pointing_at_a_missing_task_is_blocked(self):
        """Replays the reported forgery: failed verification, proof.json rewritten to 'approved' for a task that does not exist."""
        tid = self.failed_task()
        for path in (self.state("proof.json"), self.state("task-artifacts", tid, "proof.json")):
            proof = json.loads(path.read_text(encoding="utf-8"))
            proof["approval"] = {"status": "approved", "approved_by": "the-owner", "required_before_shared_state": True}
            proof["task_id"] = "task-that-does-not-exist"
            path.write_text(json.dumps(proof), encoding="utf-8")
        self.assert_blocked()
        self.state("active-task").write_text("task-that-does-not-exist", encoding="utf-8")
        self.assert_blocked("does not exist")

    def test_forged_approval_record_with_a_correct_hash_is_blocked_without_the_key(self):
        tid = self.failed_task()
        task = self.task_json(tid)
        with mock.patch.dict(os.environ, self.plain, clear=True):   # the forger computes everything it can without the key
            forged = verify.record_approval(self.state(), self.work, task, {"dependency_gate": "verified"}, "the-owner", "forged", True)
        self.assertEqual(verify.sha(verify._abody(forged)), forged["approval_sha"])
        proof_path = self.state("task-artifacts", tid, "proof.json")
        proof = json.loads(proof_path.read_text(encoding="utf-8"))
        proof["approval"] = forged
        proof_path.write_text(json.dumps(proof), encoding="utf-8")
        self.assert_blocked("not signed with the configured signing key")
        seal_only = {k: v for k, v in self.owner.items() if k != "TASKRAIL_SEAL_KEY"}   # a gate with only the seal directory
        gate = self.cli("gate", "publish", env=seal_only, check=False)
        self.assertNotEqual(gate.returncode, 0)
        self.assertIn("not in the external seal log", gate.stderr)

    def test_any_edit_to_a_signed_approval_is_blocked(self):
        tid = self.approved_task()
        path = self.state("verifications", f"{tid}.approval.json")
        original = path.read_text(encoding="utf-8")
        for field, value in (("approved_by", "someone-else"), ("accepted_unverified", True), ("task_id", "task-other")):
            rec = json.loads(original)
            rec[field] = value
            path.write_text(json.dumps(rec), encoding="utf-8")
            self.assert_blocked()
            rec["approval_sha"] = verify.sha(verify._abody(rec))   # the forger fixes the hash; the signature still fails
            path.write_text(json.dumps(rec), encoding="utf-8")
            self.assert_blocked()
        path.write_text(original, encoding="utf-8")
        self.cli("gate", "publish", env=self.owner)

    def test_approval_cannot_be_moved_to_another_task(self):
        first = self.approved_task()
        ok = self.script("ok.py", "raise SystemExit(0)\n")
        self.cli("new", "second task", "--check-command", ok, "--max-minutes", "1", env=self.owner)
        second = self.state("active-task").read_text(encoding="utf-8").strip()
        self.cli("context", "--repo", ".", env=self.owner)
        self.cli("run", "--dry", env=self.owner)
        self.cli("proof", "--check-acceptance", env=self.owner)
        rec = self.state("verifications", f"{first}.approval.json").read_text(encoding="utf-8")
        self.state("verifications", f"{second}.approval.json").write_text(rec, encoding="utf-8")
        self.assert_blocked("names a different task")
        self.assertNotEqual(self.cli("gate", "publish", "--task", "no-such-task", env=self.owner, check=False).returncode, 0)

    def test_withdrawn_approval_stays_withdrawn_when_the_old_file_is_restored(self):
        tid = self.approved_task()
        path = self.state("verifications", f"{tid}.approval.json")
        approved = path.read_text(encoding="utf-8")
        self.cli("reject", "--by", "owner", "--note", "changed my mind", env=self.owner)
        self.assert_blocked()
        path.write_text(approved, encoding="utf-8")   # the worker puts the old, genuinely signed approval back
        self.assert_blocked("withdrawn")

    def test_approval_from_an_older_version_must_be_made_again(self):
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        tid = self.new_task("--deliverable", "hello.txt")
        self.cli("run", "--dry")
        self.cli("proof", "--check-acceptance", "--strict")
        proof_path = self.state("task-artifacts", tid, "proof.json")
        proof = json.loads(proof_path.read_text(encoding="utf-8"))
        proof["approval"] = {"status": "approved", "approved_by": "human", "binding": verify.binding(self.state(), self.work, self.task_json(tid), {})}
        proof_path.write_text(json.dumps(proof), encoding="utf-8")   # exactly what 0.2.0 stored
        gate = self.cli("gate", "publish", check=False)
        self.assertNotEqual(gate.returncode, 0)
        self.assertIn("older TaskRail", gate.stderr)
        keyed = {**self.plain, "TASKRAIL_SEAL_KEY": SYNTHETIC_KEY}   # publishing needs a key: configure it, verify and approve again
        self.cli("proof", "--check-acceptance", "--strict", env=keyed)
        self.cli("approve", "--by", "human", env=keyed)
        self.cli("gate", "publish", env=keyed)

    def test_dependency_gate_approved_uses_the_same_rules(self):
        from taskrail import cli as cli_mod
        tid = self.approved_task()
        self.cli("policy", "set", "--dependency-gate", "approved", env=self.owner)   # a policy change voids the approval...
        self.assertNotEqual(self.cli("gate", "publish", env=self.owner, check=False).returncode, 0)
        self.cli("proof", "--check-acceptance", "--strict", env=self.owner)          # ...until the work is verified and approved again
        self.cli("approve", "--by", "owner", env=self.owner)
        dependent = {"id": "task-dependent", "dependencies": [tid]}
        with mock.patch.dict(os.environ, self.owner, clear=True):
            policy = cli_mod.read_proof_policy(self.work)
            self.assertEqual(cli_mod.task_dependency_blockers(self.work, dependent, policy), [])
            path = self.state("verifications", f"{tid}.approval.json")
            rec = json.loads(path.read_text(encoding="utf-8"))
            rec.pop("hmac")
            path.write_text(json.dumps(rec), encoding="utf-8")
            self.assertEqual(len(cli_mod.task_dependency_blockers(self.work, dependent, policy)), 1)


# =====================================================================================================================
class BindingToActualFiles(Workspace):
    """Verification and approval cover file contents, whether or not the task declared deliverables.
    Undeclared work is checked through `gate merge`: publish needs declared deliverables (tests/test_publication_gate.py)."""

    def approve_hello(self, *extra: str) -> str:
        tid = self.new_task(*extra)
        (self.work / "hello.txt").write_text("hello\n", encoding="utf-8")
        (self.work / "notes.txt").write_text("notes\n", encoding="utf-8")
        self.cli("run", "--dry")
        self.cli("proof", "--check-acceptance", "--strict")
        self.cli("approve", "--by", "human")
        self.cli("gate", "merge")
        return tid

    def test_edit_after_approval_is_caught_when_no_deliverable_was_declared(self):
        """Replays the reported gap with the quickstart shape: no --deliverable, approve, overwrite the output."""
        self.approve_hello()
        (self.work / "hello.txt").write_text("something else entirely\n", encoding="utf-8")
        gate = self.cli("gate", "merge", check=False)
        self.assertNotEqual(gate.returncode, 0)
        self.assertIn("Blocked merge", gate.stderr)
        status = self.cli("verify", "status", "--json", check=False)
        self.assertEqual(json.loads(status.stdout)["status"], "inconclusive")
        self.assertIn("whole workspace is bound", status.stdout)

    def test_edit_that_restores_size_and_mtime_is_still_caught(self):
        self.approve_hello()
        target = self.work / "hello.txt"
        before = target.stat()
        target.write_text("HELLO\n", encoding="utf-8")   # same length
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertNotEqual(self.cli("gate", "merge", check=False).returncode, 0)

    def test_new_file_and_deleted_file_are_changes(self):
        self.approve_hello()
        (self.work / "extra.txt").write_text("x", encoding="utf-8")
        self.assertNotEqual(self.cli("gate", "merge", check=False).returncode, 0)
        (self.work / "extra.txt").unlink()
        self.cli("gate", "merge")
        (self.work / "notes.txt").unlink()
        self.assertNotEqual(self.cli("gate", "merge", check=False).returncode, 0)

    def test_tool_caches_and_taskrail_state_do_not_invalidate(self):
        self.approve_hello()
        for d in ("__pycache__", ".pytest_cache", "node_modules"):
            (self.work / d).mkdir()
            (self.work / d / "junk").write_text("x", encoding="utf-8")
        self.cli("status")
        self.cli("gate", "merge")

    def test_declared_deliverables_bind_exactly_those_paths(self):
        self.plain = {**self.plain, "TASKRAIL_SEAL_KEY": SYNTHETIC_KEY}   # publish needs a signed approval
        self.approve_hello("--deliverable", "hello.txt")
        (self.work / "notes.txt").write_text("edited, but not a deliverable\n", encoding="utf-8")
        self.cli("gate", "publish")
        (self.work / "hello.txt").write_text("edited deliverable\n", encoding="utf-8")
        self.assertNotEqual(self.cli("gate", "publish", check=False).returncode, 0)

    def test_workspace_too_large_to_bind_is_never_verified(self):
        self.new_task()
        for i in range(6):
            (self.work / f"f{i}.txt").write_text("x", encoding="utf-8")
        self.cli("run", "--dry")
        small = {**self.plain, "TASKRAIL_BIND_MAX_FILES": "3"}
        proof = self.cli("proof", "--check-acceptance", env=small)
        self.assertIn("Verification: inconclusive", proof.stdout)
        self.assertIn("--deliverable", proof.stdout)
        self.assertNotEqual(self.cli("approve", "--by", "human", env=small, check=False).returncode, 0)

    def test_verification_made_before_workspace_binding_is_stale(self):
        tid = self.new_task()
        self.cli("run", "--dry")
        self.cli("proof", "--check-acceptance", "--strict")
        path = self.state("verifications", f"{tid}.json")
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec.pop("binding_scope")                               # the shape 0.2.0 wrote
        rec["artifacts"], rec["artifacts_digest"] = {}, verify.sha({})
        body = {k: v for k, v in rec.items() if k not in ("record_sha", "hmac")}
        rec["record_sha"] = verify.sha(body)
        path.write_text(json.dumps(rec), encoding="utf-8")
        st = verify.current_state(self.state(), self.work, self.task_json(tid), json.loads(self.state("policy.json").read_text(encoding="utf-8")).get("proof", {}))
        self.assertEqual((st["status"], st["fresh"]), ("inconclusive", False))
        self.assertIn("predates content binding", " ".join(st["reasons"]))

    def test_symlink_is_bound_as_a_link_and_never_followed(self):
        outside = self.out / "outside.txt"
        outside.write_text("one", encoding="utf-8")
        try:
            os.symlink(outside, self.work / "link.txt")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available to this account")
        first, why = verify.workspace_digest(self.work)
        outside.write_text("two", encoding="utf-8")
        self.assertEqual(verify.workspace_digest(self.work)[0], first)   # the target's content is outside the workspace
        (self.work / "link.txt").unlink()
        os.symlink(self.out / "other.txt", self.work / "link.txt")
        self.assertNotEqual(verify.workspace_digest(self.work)[0], first)  # retargeting the link is a change

    def test_mcp_new_accepts_deliverables(self):
        args = mcp_server.build_cli_args("taskrail_new", {"goal": "g", "deliverable": ["out/report.md", "-starts-with-dash"]})
        self.assertIn("--deliverable=out/report.md", args)
        self.assertIn("--deliverable=-starts-with-dash", args)
        self.assertEqual(args[-2:], ["--", "g"])
        self.assertIn("deliverable", mcp_server.TOOLS["taskrail_new"]["inputSchema"]["properties"])


# =====================================================================================================================
class BudgetAccounting(Workspace):
    """A worker's own usage report can never give budget back, and what was not counted is recorded as not counted."""

    def report(self, payload: str) -> str:
        return self.script("report.py", f"import os\nopen(os.environ['TASKRAIL_USAGE_FILE'], 'w').write({payload!r})\n")

    def run_reporting(self, payload: str) -> tuple[subprocess.CompletedProcess, dict]:
        done = self.cli("run", "--adapter", "shell", "--command", self.report(payload), check=False)
        tid = self.state("active-task").read_text(encoding="utf-8").strip()
        return done, self.task_json(tid)["execution"]

    def test_negative_report_does_not_raise_the_remaining_budget(self):
        """Replays the reported case: {"tokens": -999999} on a 1,000-token task."""
        self.new_task("--max-tokens", "1000")
        done, ex = self.run_reporting('{"tokens": -999999}')
        self.assertIn("rejected", done.stderr)
        self.assertEqual(ex["tokens_used"], 1000)
        self.assertEqual(ex["usage_invalid_runs"], 1)
        dump = self.out / "budget.txt"
        probe = self.script("probe.py", f"import os\nopen({str(dump)!r}, 'w').write(os.environ.get('TASKRAIL_MAX_TOKENS', 'unset'))\n")
        again = self.cli("run", "--adapter", "shell", "--command", probe, check=False)
        self.assertEqual(again.returncode, 2)
        self.assertIn("token budget exhausted", again.stdout)
        self.assertFalse(dump.exists(), "the worker was started again after an impossible usage report")

    def test_reports_that_cannot_be_true_are_rejected(self):
        from taskrail.cli import read_usage_report
        for i, payload in enumerate(('{"tokens": -1}', '{"tokens": true}', '{"tokens": "12"}', '{"tokens": 1.5}', '{"tokens": NaN}',
                                     '{"tokens": Infinity}', '{"tokens": null}', '{"other": 3}', '[1, 2]', 'not json', '')):
            p = self.out / f"u{i}.json"
            p.write_text(payload, encoding="utf-8")
            tokens, why = read_usage_report(p)
            self.assertIsNone(tokens, payload)
            self.assertTrue(why, payload)
        for payload, want in (('{"tokens": 0}', 0), ('{"tokens": 42, "usd": 0.1}', 42), ('{"tokens": 7.0}', 7)):
            p = self.out / "ok.json"
            p.write_text(payload, encoding="utf-8")
            self.assertEqual(read_usage_report(p), (want, None))

    def test_valid_reports_accumulate_and_the_worker_is_told_a_non_negative_remainder(self):
        self.new_task("--max-tokens", "1000")
        _, ex = self.run_reporting('{"tokens": 600}')
        self.assertEqual(ex["tokens_used"], 600)
        _, ex = self.run_reporting('{"tokens": 600}')
        self.assertEqual(ex["tokens_used"], 1200)
        refused, _ = self.run_reporting('{"tokens": 1}')
        self.assertEqual(refused.returncode, 2)

    def test_a_worker_that_reports_nothing_is_recorded_as_uncounted(self):
        self.new_task("--max-tokens", "1000")
        done = self.cli("run", "--adapter", "shell", "--command", self.script("ok.py", "raise SystemExit(0)\n"))
        self.assertIn("reported no token usage", done.stderr)
        ex = self.task_json(self.state("active-task").read_text(encoding="utf-8").strip())["execution"]
        self.assertEqual(ex["unreported_runs"], 1)
        self.assertEqual(ex.get("tokens_used", 0), 0)
        self.assertFalse(ex["last_run"]["tokens_reported"])

    def test_ledger_row_with_a_negative_amount_is_quarantined_not_summed(self):
        ledger = self.out / "ledger.jsonl"
        rows = [{"account": "paid", "kind": "settle", "usd": 4.0, "in": 10, "out": 5},
                {"account": "paid", "kind": "settle", "usd": -100.0},
                {"account": "paid", "kind": "settle", "usd": 1.0, "in": -5},
                {"account": "paid", "kind": "settle", "usd": "0"},
                {"account": "paid", "kind": "settle", "usd": float("nan")},
                {"account": "paid", "kind": "settle", "usd": None, "note": "no amount is fine"}]
        ledger.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        good, bad = ledgerio.read_ledger(ledger)
        self.assertEqual(len(good), 2)
        self.assertEqual(len(bad), 4)
        self.assertEqual(sum((r.get("usd") or 0) for r in good), 4.0)
        self.assertTrue(ledgerio.status(ledger)["blocking"])
        with self.assertRaises(ledgerio.LedgerUnreliable):
            ledgerio.require_reliable(ledger)


# =====================================================================================================================
def _detached_child(marker: pathlib.Path, delay: float) -> str:
    """Python source for a process that starts a child OUTSIDE its own process group and session, then keeps running.
    The child writes `marker` after `delay` seconds unless something stops it first. On Windows it gets a hidden console: without any
    console (DETACHED_PROCESS) the venv launcher makes Windows open a visible terminal for the real interpreter."""
    late = f"import time, pathlib; time.sleep({delay}); pathlib.Path({str(marker)!r}).write_text('escaped')"
    if os.name == "nt":
        spawn = f"subprocess.Popen([sys.executable, '-c', {late!r}], creationflags=0x08000000 | 0x00000200, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"
    else:   # setsid, then a second fork whose parent exits: the classic daemon escape from a process group
        spawn = ("subprocess.Popen([sys.executable, '-c', 'import os, sys, subprocess; subprocess.Popen([sys.executable, \"-c\", ' + repr(" + repr(late) + ") + '], start_new_session=True); os._exit(0)'], "
                 "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)")
    return f"import subprocess, sys, time\n{spawn}\n"


class ProcessLifecycle(Workspace):
    """Nothing a run started is still running after the run is over."""

    def setUp(self) -> None:
        super().setUp()
        os.environ.pop("TASKRAIL_KEEP_BACKGROUND", None)

    def strong(self) -> bool:
        from taskrail import proctree
        return proctree.Tree().containment in ("process-tree", "subreaper")   # Windows reports job-object after attach

    def test_child_that_left_the_process_group_is_stopped_at_the_time_limit(self):
        marker = self.out / "late.txt"
        code = _detached_child(marker, 3) + "time.sleep(60)\n"
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            run_tree([sys.executable, "-c", code], timeout=1.5)
        self.assertLess(time.monotonic() - t0, 20)
        if not self.strong():
            self.skipTest(f"containment here is {caught.exception.containment}: a double-forked child can escape (documented)")
        self.assertIn(caught.exception.containment, ("job-object", "subreaper"))
        time.sleep(4)
        self.assertFalse(marker.exists(), "a detached child outlived the time limit")

    def test_process_left_behind_on_normal_exit_is_stopped_and_reported(self):
        marker = self.out / "late.txt"
        done = run_tree([sys.executable, "-c", _detached_child(marker, 3) + "print('done')\n"], timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "done"))
        if not self.strong():
            self.skipTest(f"containment here is {done.containment}")
        self.assertTrue(done.leftover)
        self.assertTrue(done.leftover_stopped)
        time.sleep(4)
        self.assertFalse(marker.exists(), "a background process outlived the command that started it")

    def test_a_child_started_while_the_processes_are_listed_is_found(self):
        from taskrail import proctree
        me = os.getpid()
        parent_exiting = {101: (me, 101, 101, "Z", "parent")}          # read just before it started 102 and exited
        reparented = {102: (me, 102, 102, "S", "child")}
        with mock.patch.object(proctree, "WINDOWS", False), mock.patch.object(proctree, "_enable_subreaper", lambda: True), \
                mock.patch.object(proctree, "_proc_table", side_effect=[{}, parent_exiting, reparented, reparented]), mock.patch.object(proctree.Tree, "_reap"):
            tree = proctree.Tree()
            tree.pid = 100
            self.assertEqual([p["pid"] for p in tree.survivors()], [102])

    def test_background_processes_can_be_allowed_by_the_caller_or_the_owner(self):
        for how in ("caller", "owner"):
            marker = self.out / f"kept-{how}.txt"
            code = _detached_child(marker, 1.5) + "print('done')\n"
            if how == "caller":
                done = run_tree([sys.executable, "-c", code], timeout=30, reap="timeout")
            else:
                with mock.patch.dict(os.environ, {"TASKRAIL_KEEP_BACKGROUND": "1"}):
                    done = run_tree([sys.executable, "-c", code], timeout=30)
            self.assertFalse(done.leftover_stopped)
            deadline = time.monotonic() + 15
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertTrue(marker.exists(), how)

    def test_output_and_exit_code_are_unchanged_for_ordinary_commands(self):
        done = run_tree([sys.executable, "-c", "import sys; print(sys.stdin.read().upper()); sys.stderr.write('e'); sys.exit(3)"], input="abc", timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip(), done.stderr), (3, "ABC", "e"))
        self.assertEqual(done.leftover, [])

    def test_timeout_carries_the_output_collected_so_far(self):
        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            run_tree([sys.executable, "-u", "-c", "import time; print('partial', flush=True); time.sleep(60)"], timeout=2)
        self.assertIn("partial", caught.exception.stdout or "")

    def test_cli_run_kills_a_detached_worker_child_at_the_limit(self):
        self.new_task("--max-minutes", "0.03")
        marker = self.out / "worker-late.txt"
        worker = self.script("worker.py", _detached_child(marker, 4) + "time.sleep(60)\n")
        done = self.cli("run", "--adapter", "shell", "--command", worker, check=False)
        self.assertEqual(done.returncode, 2)
        tid = self.state("active-task").read_text(encoding="utf-8").strip()
        self.assertEqual(self.task_json(tid)["execution"]["state"], "killed")
        if not self.strong():
            self.skipTest("weaker containment on this platform")
        time.sleep(5)
        self.assertFalse(marker.exists(), "a worker's detached child outlived the task's time limit")


# =====================================================================================================================
class CiVerification(unittest.TestCase):
    """The live CI check can pass, asks only for fields the tool has, and a result always says where it came from."""

    SHA = "a" * 40

    def run_live(self, runs, views):
        calls = []

        def fake(args):
            calls.append(args)
            if args[:2] == ["run", "list"]:
                return runs
            return views.get(args[2])

        with mock.patch.object(profiles, "_gh_json", fake):
            out = profiles.run(pathlib.Path("."), {"profile": "ci_commit", "args": {"repo": "o/r", "sha": self.SHA, "expect_jobs": 2}})
        return out, calls

    def test_live_query_passes_on_a_green_commit_and_never_asks_run_list_for_jobs(self):
        runs = [{"databaseId": 7, "headSha": self.SHA, "status": "completed", "conclusion": "success"},
                {"databaseId": 8, "headSha": "b" * 40, "status": "completed", "conclusion": "failure"}]
        out, calls = self.run_live(runs, {"7": {"jobs": [{"conclusion": "success"}, {"conclusion": "success"}]}})
        self.assertEqual(out["status"], "pass", out)
        self.assertEqual(out["evidence"]["source"], "gh (live)")
        fields = calls[0][calls[0].index("--json") + 1].split(",")
        self.assertNotIn("jobs", fields)                       # `gh run list` rejects that field
        self.assertEqual([c[:3] for c in calls[1:]], [["run", "view", "7"]])   # only the exact commit's run is expanded

    def test_live_query_fails_on_a_red_job_and_is_inconclusive_when_gh_cannot_answer(self):
        runs = [{"databaseId": 7, "headSha": self.SHA, "status": "completed", "conclusion": "success"}]
        out, _ = self.run_live(runs, {"7": {"jobs": [{"conclusion": "success"}, {"conclusion": "failure"}]}})
        self.assertEqual(out["status"], "fail")
        out, _ = self.run_live(runs, {})            # the jobs query failed: never a pass on a partial answer
        self.assertEqual(out["status"], "inconclusive")
        out, _ = self.run_live(None, {})
        self.assertEqual(out["status"], "inconclusive")
        out, _ = self.run_live(runs, {"7": {"jobs": []}})
        self.assertEqual(out["status"], "inconclusive")

    def test_saved_file_result_is_labelled_and_a_contract_can_require_the_live_answer(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            green = [{"headSha": self.SHA, "status": "completed", "conclusion": "success", "jobs": [{"conclusion": "success"}]}]
            (root / "runs.json").write_text(json.dumps(green), encoding="utf-8")
            args = {"runs_json": "runs.json", "sha": self.SHA}
            out = profiles.run(root, {"profile": "ci_commit", "args": args})
            self.assertEqual(out["status"], "pass")                       # unchanged behaviour for existing contracts...
            self.assertIn("not independent", out["evidence"]["source"])   # ...but the evidence no longer looks like the provider's answer
            strict = profiles.run(root, {"profile": "ci_commit", "args": {**args, "require_live": True}})
            self.assertEqual(strict["status"], "inconclusive")
            self.assertEqual(profiles.run(root, {"profile": "ci_commit", "args": {"sha": self.SHA}})["status"], "inconclusive")  # neither source named
            green[0]["jobs"][0]["conclusion"] = "failure"
            (root / "runs.json").write_text(json.dumps(green), encoding="utf-8")
            self.assertEqual(profiles.run(root, {"profile": "ci_commit", "args": args})["status"], "fail")


if __name__ == "__main__":
    unittest.main()
