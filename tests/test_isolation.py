"""A task that needs isolation runs only in the OpenShell sandbox a person set up. OpenClaw and OpenShell are stand-ins here; the real ones: examples/openshell_assessment."""
import json, os, sys, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_authorization import Base  # noqa: E402
from taskrail import boundary, isolation  # noqa: E402

HASH = "ab" * 32
FAKE = r'''
import io, json, pathlib, shutil, sys, tarfile
d = pathlib.Path(__file__).parent; a = sys.argv[1:]; st = d / "state.json"
s = json.loads(st.read_text()) if st.exists() else {}
was = json.dumps(s)
def save():
    if json.dumps(s) != was: st.write_text(json.dumps(s))  # questions are asked in parallel
def out(x): print(json.dumps(x)); save(); sys.exit(0)
def no(x): print(x, file=sys.stderr); save(); sys.exit(1)
box = d / "box"
bad = s.get("bad", {})
if a[0] == "agent":
    s["argv"] = a; sid = a[a.index("--session-id") + 1]; agent = a[a.index("--agent") + 1] if "--agent" in a else "main"; s["ran"] = agent
    if agent != "boxed": pathlib.Path("out.txt").write_text("42"); out({"key": f"agent:{agent}:explicit:{sid}"})
    s["key"] = f"agent:boxed:explicit:{sid}"
    if bad.get("no_sandbox"): out({"key": s["key"]})
    s["deleted"] = []; shutil.rmtree(box, ignore_errors=True); shutil.copytree(s["cfg"]["agents"]["entries"]["boxed"]["workspace"], box)
    s["seen"] = sorted(p.relative_to(box).as_posix() for p in box.rglob("*") if p.is_file())
    (box / "out.txt").write_text(s.get("writes", "42")); (box / "other.txt").write_text("not declared"); out({"key": s["key"]})
if a[:2] == ["sessions", "archive"]: s["archived"] = a[2]; out({"results": [{"key": a[2], "ok": True}]})
if a[:2] == ["config", "get"]:
    if a[2] == "agents.entries": out((s.get("cfg") or {}).get("agents", {}).get("entries", {"main": {}}))
    x = (s.get("cfg") or {}).get("plugins", {}).get("entries", {}).get("openshell")
    if not x: no("unset")
    if a[2].endswith("policy"): print(x["config"]["policy"]); sys.exit(0)
    out({**x, "enabled": bad.get("enabled", True), "config": {**x["config"], **bad.get("config", {})}})
if a[:2] == ["agents", "add"]: out({"ok": True})
if a[:2] == ["config", "patch"]: s["cfg"] = json.loads(pathlib.Path(a[a.index("--file") + 1]).read_text()); out({})
if a[:2] == ["sandbox", "explain"]:
    e = s["cfg"]["agents"]["entries"]["boxed"]
    out({"sandbox": {"mode": "all", "backend": "openshell", "scope": "session", "sessionIsSandboxed": True, "effectiveHostWorkspaceRoot": e["workspace"],
         "tools": {"allow": e["tools"]["sandbox"]["tools"]["allow"] + ["view_image"]}, **bad.get("sandbox", {})}, "elevated": {"allowedByConfig": False, **bad.get("elevated", {})}})
if a[:2] == ["sandbox", "list"] and "-o" in a: out({"sandboxes": []}) if not bad.get("shell_down") else no("connection refused")
if a[:2] == ["sandbox", "list"]:
    k = s.get("key", "x"); rows = [{"containerName": "oc-1", "backendId": "openshell", "sessionKey": k + ":workspace:" + "0" * 32}] if not bad.get("no_sandbox") else []
    rows += [{"containerName": "oc-foreign", "backendId": "openshell", "sessionKey": "agent:boxed:explicit:taskrail-0000000000"}]
    if "rows" in bad: rows = bad["rows"]
    if bad.get("two"): rows.append({"containerName": "oc-2", "backendId": "openshell", "sessionKey": k})
    out({"containers": rows})
if a[:2] == ["sandbox", "create"]: s["made"] = a[a.index("--name") + 1]; out({})
if a[:2] == ["sandbox", "delete"]: s.setdefault("deleted", []).append(a[2]); save(); sys.exit(0)
if a[:2] == ["sandbox", "get"]:
    if a[2] in s.get("deleted", []) and not bad.get("stays"): no("sandbox not found")
    out({"id": "id-1", "created_at": "now"})
if a[:2] == ["policy", "get"]: out({"hash": bad.get("hash", s["hash"]), "policy": {"landlock": {"compatibility": bad.get("landlock", "hard_requirement")}}})
if a[0] == "logs":
    print("" if bad.get("no_log") else f"[1.0] [sandbox] [OCSF ] [ocsf] CONFIG:LOADED [INFO] Policy loaded [hash:{bad.get('log_hash', s['hash'])}]\n[2.5] [sandbox] [OCSF ] [ocsf] NET:OPEN [MED] DENIED "
          "/usr/bin/python3.12(77) -> 172.17.0.1:18590 [policy:- engine:opa] [reason:transparent_tcp_policy_denied]\n"
          "[2.6] [sandbox] [OCSF ] [ocsf] HTTP:POST [MED] DENIED POST http://1.1.1.1:1/stats [policy:- engine:l7] [reason:L7_REQUEST deny reason=POST /stats not permitted by policy]"); save(); sys.exit(0)
if a[:2] == ["sandbox", "exec"] and "ls" in a:
    print("\n".join(n for n in a[a.index("ls") + 3:] if (box / n).exists())); sys.exit(2)
if a[:2] == ["sandbox", "exec"]:
    b = io.BytesIO(); t = tarfile.open(fileobj=b, mode="w")
    for n in a[a.index("tar") + 4:]:
        if (box / n).exists(): t.add(box / n, n)
    if bad.get("tar"):
        i = tarfile.TarInfo(bad["tar"][0]); i.type = bad["tar"][1].encode(); i.linkname = "/etc/passwd"; t.addfile(i)
    t.close(); sys.stdout.buffer.write(b.getvalue()[:-9000] if bad.get("cut") else b.getvalue()); save(); sys.exit(bad.get("tar_exit", 0))
if a == ["--version"]: print("stand-in 1"); save(); sys.exit(0)
no("unknown " + " ".join(a))
'''


class Isolation(Base):
    def setUp(self):
        super().setUp()
        self.assertIsNone(isolation.open_folder(self.d), "these tests need a TMPDIR that other users cannot write to (umask 022)")
        (self.d / "auth").mkdir()
        (self.d / "fake.py").write_text(FAKE, encoding="utf-8")
        (self.d / "check.py").write_text("import pathlib, sys; sys.exit(0 if pathlib.Path('out.txt').read_text() == '42' else 1)", encoding="utf-8")
        (self.d / "pol.yaml").write_text("version: 1\n", encoding="utf-8")
        (self.p / "in.txt").write_text("input", encoding="utf-8")
        self.grant(worker=[str(self.prog), "agent", "--agent", "main"])
        self.state(hash=HASH)

    def state(self, **kw):
        f = self.d / "state.json"; s = json.loads(f.read_text()) if f.exists() else {}
        s.update(kw); f.write_text(json.dumps(s)); return s

    def isolate(self, *a):
        return self.tr("isolate", "--policy", str(self.d / "pol.yaml"), "--image", "img:1", "--openshell", str(self.prog), "--yes", *a)

    def ready(self, *a):
        r = self.isolate(*a); self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertEqual(self.tr("init").returncode, 0)

    def new(self, *a, iso=True):
        r = self.tr("new", "g", "--check-command", self.check, "--deliverable", "out.txt", *(["--isolation", "openshell"] if iso else []), *a)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(self.tr("context", "--repo", ".").returncode, 0)

    def run_(self):
        return self.tr("run", "--adapter", "shell", "--instructions", "do it")

    def proof(self):
        return self.tr("proof", "--check-acceptance", "--strict")

    def record(self):
        return next((self.p / ".taskrail").rglob("artifacts/run-*/isolation.json"))

    def test_the_work_is_done_inside_and_only_declared_files_come_back(self):
        self.ready(); self.new()
        r = self.run_(); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("python3.12 to 172.17.0.1:18590", r.stdout)
        s = self.state()
        self.assertEqual(s["ran"], "boxed"); self.assertEqual(s["argv"].count("--agent"), 1)
        self.assertIn("You work inside a sandbox", s["argv"][s["argv"].index("-m") + 1])
        self.assertEqual(s["seen"], ["in.txt"]); self.assertIn("oc-1", s["deleted"]); self.assertNotIn("oc-foreign", s["deleted"])
        self.assertEqual((self.p / "out.txt").read_text(), "42"); self.assertFalse((self.p / "other.txt").exists())
        p = self.proof(); self.assertIn("Verification: verified", p.stdout + p.stderr)
        rec = json.loads(self.record().read_text())
        self.assertTrue(rec["deleted"]); self.assertEqual(rec["policy"]["hash"], HASH); self.assertEqual([x["to"] for x in rec["refused_connections"]], ["172.17.0.1:18590", "POST http://1.1.1.1:1/stats"]); self.assertIn("2 (python3.12 to 172.17.0.1:18590, POST http://1.1.1.1:1/stats)", r.stdout)

    def test_a_task_without_it_runs_as_before(self):
        self.ready(); self.new(iso=False)
        self.assertEqual(self.run_().returncode, 0); self.assertEqual(self.state()["ran"], "main")
        self.assertIn("Verification: verified", self.proof().stdout)

    def test_always_covers_every_task(self):
        self.ready("--always"); self.new(iso=False)
        self.assertEqual(self.run_().returncode, 0); self.assertEqual(self.state()["ran"], "boxed")

    def test_nothing_starts_when_the_sandbox_is_not_certain(self):
        self.ready(); self.new()
        for bad, says in (({"sandbox": {"mode": "off"}}, "mode"), ({"sandbox": {"backend": "docker"}}, "backend"), ({"sandbox": {"scope": "shared"}}, "scope"),
                          ({"sandbox": {"sessionIsSandboxed": False}}, "sessionIsSandboxed"), ({"sandbox": {"effectiveHostWorkspaceRoot": "/"}}, "folder"),
                          ({"sandbox": {"tools": {"allow": ["exec", "web_fetch"]}}}, "web_fetch"), ({"sandbox": {"tools": {"allow": []}}}, "tools"), ({"sandbox": {"tools": {}}}, "tools"),
                          ({"elevated": {"allowedByConfig": True}}, "elevated"), ({"enabled": False}, "plugin is off"), ({"config": {"mode": "mirror"}}, "copies everything back"),
                          ({"config": {"autoProviders": True}}, "credentials"), ({"config": {"providers": ["x"]}}, "credentials"), ({"config": {"from": "other"}}, "another policy"),
                          ({"config": {"policy": "/tmp/x"}}, "another policy"), ({"shell_down": True}, "OpenShell does not answer")):
            self.state(bad=bad, ran=None)
            r = self.run_()
            self.assertEqual(r.returncode, 2, (bad, r.stdout, r.stderr)); self.assertIn(says, r.stderr, bad); self.assertIn("Nothing was started", r.stderr)
            self.assertIsNone(self.state()["ran"], bad)
            self.assertEqual(self.tr("isolate", "--check").returncode, 1)
        self.assertFalse((self.p / "out.txt").exists())
        self.state(bad={}); self.assertEqual(self.run_().returncode, 0)  # and it is not stuck afterwards

    def test_always_leaves_no_way_for_older_tasks_and_unfinished_setups(self):
        self.tr("init"); self.new(iso=False); self.ready("--always")
        r = self.run_(); self.assertIn("made before that", r.stderr); self.assertNotIn("ran", self.state())
        self.new(iso=False); self.state(bad={"landlock": "best_effort"}); self.assertNotEqual(self.isolate().returncode, 0); self.state(bad={})  # a second setup that fails half-way
        r = self.run_(); self.assertNotEqual(r.returncode, 0); self.assertNotIn("ran", self.state(), r.stdout)
        self.assertNotEqual(self.tr("new", "g", "--deliverable", "out.txt").returncode, 0)
        self.assertIn("did not finish", self.tr("isolate", "--check").stdout)

    def test_files_are_not_brought_back_when_the_sandbox_is_not_confirmed(self):
        self.ready(); (self.p / "out.txt").write_text("mine"); self.new(); self.state(bad={"log_hash": "ee" * 32}); self.run_()
        self.assertEqual((self.p / "out.txt").read_text(), "mine")

    def test_a_declared_folder_holds_only_what_came_out(self):
        self.ready(); r = self.tr("new", "g", "--check-command", self.check, "--deliverable", "out.txt", "--deliverable", "lib", "--isolation", "openshell"); self.assertIn("run on this machine", r.stdout)
        (self.p / "lib").mkdir(); (self.p / "lib/a.py").write_text("1"); (self.p / "lib/.env").write_text("K=1"); self.tr("context", "--repo", ".")
        r = self.run_(); self.assertEqual(r.returncode, 0, r.stderr); self.assertIn("lib/.env looks like", r.stdout); self.assertIn("lib/a.py", self.state()["seen"]); self.assertNotIn("lib/.env", self.state()["seen"])
        self.assertIn("did not come out of the sandbox", self.proof().stdout)
        (self.p / "lib/.env").unlink(); (self.p / "lib/__pycache__").mkdir(); (self.p / "lib/__pycache__/a.pyc").write_text("x"); self.assertIn("Verification: verified", self.proof().stdout)
        (self.p / "lib/planted.py").write_text("1"); self.assertNotIn("Verification: verified", self.proof().stdout)

    def test_git_data_is_refused_before_anything_goes_in(self):
        self.ready(); (self.p / ".git").mkdir(); (self.p / ".git/config").write_text("token")
        self.tr("new", "g", "--deliverable", ".git", "--isolation", "openshell"); self.tr("context", "--repo", ".")
        self.assertIn("Git data", self.run_().stderr); self.assertNotIn("ran", self.state())

    def test_a_program_that_hangs_ends_with_all_it_started(self):
        (self.d / "fake.py").write_text("import time; print('x', flush=True); time.sleep(30)"); t = time.monotonic()
        with self.assertRaisesRegex(isolation.Problem, "within 2 seconds"): isolation._ask([str(self.prog)], self.env, 2)
        self.assertLess(time.monotonic() - t, 10)

    def test_a_busy_openclaw_is_asked_again_and_a_real_refusal_is_not(self):
        busy, good = (1, '{"issues": [{"message": "a lock is held; retry when it finishes. x"}]}', "warning"), (0, '{"a": 1}', "")
        with mock.patch.object(isolation.time, "sleep"):
            for answers, asked in (([busy, busy, good], 3), ([busy] * 9, 4), ([(1, '{"issues": [{"message": "no such setting"}]}', "warning")] * 9, 1)):
                with mock.patch.object(isolation, "_ask", side_effect=answers) as ask:
                    if good in answers: self.assertEqual(isolation._json([], {}, "what"), {"a": 1})
                    else: self.assertRaisesRegex(isolation.Problem, "what: (a lock|no such)", isolation._json, [], {}, "what")
                self.assertEqual(ask.call_count, asked)

    def test_a_worker_call_that_leads_elsewhere(self):
        for w in ("--local", "--session-key=agent:main:x", "--to"):
            with self.assertRaises(SystemExit): isolation.on_agent(["openclaw", "agent", "--agent", "main", w, "x"], "boxed")
        self.assertEqual(isolation.on_agent(["openclaw", "--profile", "p", "agent", "--agent=main", "--json"], "boxed"), ["openclaw", "--profile", "p", "agent", "--agent", "boxed", "--json"])

    def test_names_from_the_sandbox(self):
        for good in ("a.txt", "a/b.c", "é/x"): self.assertTrue(isolation._plain(good), good)
        for bad in (".git/config", "lib/.git/config", "lib/.GIT./x", "lib/git~1/x", "a/.taskrail/x", "../x", "/x", "a//b", "a\\b", "c:x", "nul", "a/con.txt", "x ", "a\x1b[2J", "a\nb"): self.assertFalse(isolation._plain(bad), bad)
        out = isolation.line({"problems": ["a\x1b[2J\nb"]}); self.assertNotIn("\x1b", out); self.assertNotIn("\n", out)
        line = "[7.5] [sandbox] [OCSF ] [ocsf] HTTP:POST [MED] DENIED POST http://1.1.1.1:1/stats [policy:- engine:l7] [http_event_kind:decision request_sequence:1 reason:L7_REQUEST deny POST 1.1.1.1:1/stats reason=POST /stats not permitted by policy]"
        self.assertEqual(isolation.denials(line + "\n" + line.replace("DENIED", "ALLOWED")), [{"time": 7.5, "program": None, "to": "POST http://1.1.1.1:1/stats", "reason": "POST /stats not permitted by policy"}])
        self.assertEqual(isolation.denials("[1.0] [sandbox] [INFO ] [x] /tmp/[1.0] [sandbox] [OCSF ] [ocsf] NET:OPEN [MED] DENIED /a(1) -> 1.1.1.1:1"), [])

    def test_a_changed_policy_file_or_removed_setup_stops_it(self):
        self.ready(); self.new()
        pol = isolation.folder(self.p) / "policy.yaml"; old = pol.read_bytes(); pol.write_bytes(old + b"#")
        self.assertIn("policy file changed", self.run_().stderr)
        pol.write_bytes(old); self.tr("isolate", "--off")
        self.assertNotEqual(self.run_().returncode, 0); self.assertNotIn("ran", self.state())

    def test_a_new_policy_needs_a_new_task(self):
        self.ready(); self.new(); self.state(hash="cd" * 32); self.ready()
        r = self.run_(); self.assertEqual(r.returncode, 2); self.assertIn("another policy", r.stderr)

    def test_a_command_on_this_machine_is_refused(self):
        self.ready(); self.new()
        r = self.tr("run", "--adapter", "shell", "--command", f"{self.check}")
        self.assertNotEqual(r.returncode, 0); self.assertIn("Isolation required", r.stderr)

    def test_the_mark_cannot_be_taken_out_of_the_task(self):
        self.ready(); self.new()
        for f in (self.p / ".taskrail").rglob("*.json"):
            t = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(t, dict) and isinstance(t.get("acceptance_checks"), list):
                t["acceptance_checks"] = [c for c in t["acceptance_checks"] if c.get("type") != "isolation"]; f.write_text(json.dumps(t), encoding="utf-8")
        r = self.run_(); self.assertNotEqual(self.state().get("ran"), "main", r.stdout + r.stderr)
        self.assertNotIn("Verification: verified", self.proof().stdout)

    def test_what_cannot_be_confirmed_afterwards_is_not_verified(self):
        self.ready()
        for bad, says in (({"no_sandbox": True}, "no sandbox"), ({"two": True}, "more than one"), ({"hash": "ee" * 32}, "another policy"), ({"log_hash": "ee" * 32}, "another policy"),
                          ({"no_log": True}, "log"), ({"tar": ["../evil", "0"]}, "not a plain declared"), ({"tar": ["out.txt", "2"]}, "not a plain declared"), ({"tar": ["other.txt", "0"]}, "not a plain declared"), ({"tar": ["OUT.txt", "0"]}, "not a plain declared"), ({"cut": 1}, "completely"), ({"tar_exit": 1}, "completely"),
                          ({"rows": [None]}, "NOT confirmed")):
            self.new(); self.state(bad=bad)
            r = self.run_(); self.assertIn("Isolation NOT confirmed", r.stdout, (bad, r.stderr)); self.assertIn(says, r.stdout)
            p = self.proof(); self.assertNotIn("Verification: verified", p.stdout); self.assertIn("worker_in_openshell", p.stdout)
        self.assertFalse((self.p.parent / "evil").exists())

    def test_an_altered_record_log_or_file_is_not_verified(self):
        for what in ("record", "log", "file", "gone"):
            self.ready(); self.new(); self.assertEqual(self.run_().returncode, 0)
            runs = sorted((self.p / ".taskrail").rglob("artifacts/run-*/isolation.json"), key=lambda f: f.stat().st_mtime)
            f = {"record": runs[-1], "gone": runs[-1], "log": runs[-1].with_name("openshell.log"), "file": self.p / "out.txt"}[what]
            f.unlink() if what == "gone" else f.write_bytes(f.read_bytes() + b" ")
            self.assertNotIn("Verification: verified", self.proof().stdout, what)

    def test_a_sandbox_that_stays_is_named_and_tried_again(self):
        self.ready(); self.new(); self.state(bad={"stays": True})
        r = self.run_(); self.assertIn("oc-1", r.stderr); self.assertIn("deleted", r.stderr)
        self.assertIn("No check was run", self.proof().stdout + self.proof().stderr)
        self.state(bad={}); self.assertIn("Verification: verified", self.proof().stdout)

    def test_setup_refuses_a_policy_without_hard_file_rules_and_foreign_settings(self):
        self.state(bad={"landlock": "best_effort"}); r = self.isolate(); self.assertNotEqual(r.returncode, 0); self.assertIn("hard_requirement", r.stderr)
        self.assertIn(self.state()["made"], self.state()["deleted"])
        self.state(bad={}, cfg={"plugins": {"entries": {"openshell": {"config": {"policy": "/etc/own.yaml"}}}}})
        r = self.isolate(); self.assertNotEqual(r.returncode, 0); self.assertIn("/etc/own.yaml", r.stderr)
        self.state(cfg={"agents": {"entries": {"boxed": {"workspace": "/home/x"}}}})
        self.assertIn("already has an agent", self.isolate().stderr)
        self.assertTrue(isolation.load(self.p)["unfinished"]); self.assertEqual(self.tr("isolate", "--check").returncode, 1)

    @unittest.skipIf(os.name == "nt", "file modes")
    def test_a_folder_others_can_write_to_is_named_before_the_start(self):
        self.ready(); self.new(); self.d.chmod(0o775); self.addCleanup(self.d.chmod, 0o700)
        r = self.run_(); self.assertEqual(r.returncode, 2); self.assertIn("chmod go-w", r.stderr)

    def test_an_agent_cannot_set_it_up_or_switch_it_off(self):
        self.ready()
        for a in (["--off"], ["--policy", str(self.d / "pol.yaml"), "--image", "i", "--yes"]):
            r = self.tr("isolate", *a, **{boundary.CONTEXT_VAR: "worker"})
            self.assertNotEqual(r.returncode, 0, a); self.assertIsNotNone(isolation.load(self.p))

    def test_through_mcp(self):
        self.ready()
        out = self.mcp(("do", {"goal": "g", "deliverable": ["out.txt"], "check_command": [self.check], "isolation": "openshell"}))
        self.assertIn("erified", out[0][1]); self.assertEqual(self.state()["ran"], "boxed", out)

    def test_without_setup_or_files_no_task_is_made(self):
        self.tr("init"); r = self.tr("new", "g", "--isolation", "openshell", "--deliverable", "out.txt"); self.assertIn("not set up", r.stderr)
        self.ready(); r = self.tr("new", "g", "--isolation", "openshell"); self.assertIn("--deliverable", r.stderr)


if __name__ == "__main__":
    unittest.main()
