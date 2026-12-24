"""What leaves the machine is redacted by default; the private record is not touched. All credentials here are synthetic and
joined at run time, so a secret scanner has nothing to find in this file."""
import contextlib, io, json, os, pathlib, subprocess, sys, tarfile, tempfile, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from taskrail import audit, impact, impact_cli, prooflab  # noqa: E402

try:
    from taskrail import redact
except ImportError:  # the code before this feature: the end-to-end tests still run there and fail
    redact = None

J = "".join
USER, HOST = "zorblatt", "quuxbox7"
PEM = J(["-----BEGIN RSA PRIV", "ATE KEY-----\n", "MIIBsynthetic0000\n", "Qk1synthetic1111==\n", "-----END RSA PRIV", "ATE KEY-----"])
SECRETS = {
    "openai": J(["s", "k-proj-", "Ab1" * 10]), "anthropic": J(["s", "k-ant-api03-", "Cd2" * 10]), "github": J(["gh", "p_", "Ef3" * 12]),
    "github_pat": J(["github", "_pat_", "Gh4" * 12]), "aws": J(["AK", "IA", "ABCDEFGH23456789"]),
    "jwt": J(["ey", "JhbGciOiJIUzI1NiJ9", ".", "eyJzdWIiOiJzeW50aGV0aWMifQ", ".", "c2lnbmF0dXJlMTIz"]),
}
PASSWORD = "Tr0ub4dor&3zz"
EMAIL = "pat.sample@corp-mail.example.org"
HOMES = {"windows": "C:\\Users\\wilhelmina\\proj\\a.py", "macos": "/Users/marguerite/proj/a.py", "linux": "/home/bartholomew/proj/a.py"}
NEEDLES = [*SECRETS.values(), PASSWORD, EMAIL, "wilhelmina", "marguerite", "bartholomew", "MIIBsynthetic", "Qk1synthetic", USER, HOST]
DIRTY = "\n".join([*(f"{k} {v}" for k, v in SECRETS.items()), f"password={PASSWORD}", EMAIL, *HOMES.values(), PEM, f"{USER} on {HOST}"])
USEFUL = "Ran 12 tests in 0.5s FAILED (failures=1) exit code 3 src/home/index.py:42 sha256 " + "ab12" * 16


def env(**extra):
    return {**os.environ, "USERNAME": USER, "USER": USER, "LOGNAME": USER, "COMPUTERNAME": HOST, "HOSTNAME": HOST, **extra}


class Base(unittest.TestCase):
    def assertClean(self, text, where=""):
        for n in NEEDLES:
            for form in (n, json.dumps(n)[1:-1]):
                self.assertNotIn(form, text, where)


@unittest.skipIf(redact is None, "no shared redaction in this version")
class Shared(Base):
    def setUp(self):
        p = mock.patch.dict(os.environ, env())
        p.start()
        self.addCleanup(p.stop)

    def test_text_and_useful_evidence(self):
        out = redact.redact_text(DIRTY + "\n" + USEFUL)
        self.assertClean(out)
        self.assertIn(USEFUL, out)
        self.assertEqual(redact.redact_text(out), out)  # stable

    def test_json_keys_and_values_stay_valid(self):
        obj = {"n": 3, "ok": True, HOMES["windows"]: 1, HOMES["linux"]: {"x": [DIRTY, None, 1.5]}, "password": PASSWORD, "apiKey": "plain-word",
               "argv": ["tool", "--token", "plainword"], "lines": PEM.split("\n"), "approved_by": "Someone Real", "max_tokens": 500, "token": None}
        for text in (json.dumps(obj), json.dumps(obj, indent=2), json.dumps(json.dumps(obj)), json.dumps({"log": json.dumps({"inner": json.dumps(obj)})})):
            out = redact.redact_text(text)
            json.loads(out)
            self.assertClean(out)
            for word in ("plain-word", "plainword", "Someone Real"):
                self.assertNotIn(word, out)
        new = redact.redact(obj)
        self.assertEqual((new["n"], new["ok"], new["max_tokens"], new["token"]), (3, True, 500, None))
        self.assertEqual(len(new), len(obj))

    def test_keys_that_become_equal_are_all_kept(self):
        self.assertEqual(sorted(redact.redact({"/home/bartholomew": 1, "/Users/marguerite": 2}).values()), [1, 2])

    def test_escapes_do_not_hide_anything(self):
        for depth in range(4):
            text = "prefix " + "\n".join([DIRTY])  # not JSON as a whole, but holds an escaped string
            for _ in range(depth):
                text = json.dumps(text)[1:-1]
            self.assertClean(redact.redact_text("log: " + text), f"escaped {depth} times")

    def test_path_spellings(self):
        for p in ("c:/users/wilhelmina/x", "/c/Users/wilhelmina/x", "/mnt/c/Users/wilhelmina/x", "C%3A%5CUsers%5Cwilhelmina%5Cx", "file:///home/bartholomew/x",
                  "-I/home/bartholomew/include", "\x1b[31m/home/bartholomew/x", "../../home/bartholomew/x", "C:\\Users\\Jane wilhelmina\\x",
                  "C--Users-wilhelmina-proj", "\\\\wsl$\\Ubuntu\\home\\bartholomew\\x", "PATH=/usr/bin:/home/bartholomew/bin", "%2Fhome%2Fbartholomew%2Fx"):
            self.assertClean(redact.redact_text(p), p)
        for p in ("src/home/index.tsx", "https://example.com/Users/list", "C:\\Users\\Public\\x", "tests/test_a.py::T::test_b"):
            self.assertEqual(redact.redact_text(p), p)

    def test_named_secrets(self):
        for t in (f"password: {PASSWORD}", f'{{"password": "{PASSWORD}"', f"--password {PASSWORD}", f"DB_PASSWORD='{PASSWORD}'", f"x token: password={PASSWORD}",
                  f"postgres://app:{PASSWORD}@db/x", f"\\\"client_secret\\\": \\\"{PASSWORD}\\\""):
            self.assertClean(redact.redact_text(t), t)
        for t in ("tokens=120 max_token: 500", "unexpected token: foo", "password=None", "test_password: ok", "listening on 127.0.0.1:80"):
            self.assertEqual(redact.redact_text(t), t)

    def test_workspace_becomes_relative(self):
        root = "D:\\clients\\acme"
        for t in ("D:\\clients\\acme\\src\\a.py", "D:/clients/acme/src/a.py", "/d/clients/acme/src/a.py", "D:\\\\clients\\\\acme\\\\src\\\\a.py"):
            out = redact.redact_text(t, root)
            self.assertTrue(out.startswith("<work>") and out.endswith("a.py"), out)
        self.assertEqual(redact.redact_text("D:\\clients\\acme-2\\x", root), "D:\\clients\\acme-2\\x")

    def test_forms_found_in_review(self):
        for s in ('password: str = "hunter2x"', 'password := "hunter2x"', 'os.environ["DB_PASSWORD"] = "hunter2x"', "api_key: Optional[str] = 'hunter2x'",
                  """curl -H 'Cookie: sid="hunter2x"; b=1' https://h""", """curl -H 'Authorization: Digest username="u", response="hunter2x"' https://h""",
                  'curl -H "Cookie: sid=\\"hunter2x\\"" https://h', '{"password": "hunter2x", "password": "ok"}', '{"a": [{"token": "hunter2x9", "token": null}]}'):
            out = redact.redact_text(s)
            self.assertNotIn("hunter2x", out, s)
            self.assertEqual(redact.redact_text(out), out)
            if s.startswith("{"):
                json.loads(out)
        self.assertTrue(redact.redact_text("curl -H 'Cookie: sid=1a2b' https://h").endswith("' https://h"))
        self.assertNotIn("rosebud", json.dumps(redact.redact({"password": {"value": "rosebud"}, "secret": {"now": ["rosebud"]}, "api_key": {"value": "rosebud"}})))
        self.assertEqual(redact.redact({"token": {"in": 3, "note": "cached"}}), {"token": {"in": 3, "note": "cached"}})
        self.assertEqual(redact.redact_text("if password == expected: x = 1"), "if password == expected: x = 1")

    def test_nested_cookies_and_repeated_numbered_names(self):
        for s in ('{"password#2": "hunter2x", "password#2": "hunter2x"}', '{"cookie": {"sid": "hunter2x"}}'):
            self.assertNotIn("hunter2x", redact.redact_text(s))

    def test_headers(self):
        for t in ("Authorization: token opaquevalue", "< Set-Cookie: sid=opaquevalue; Path=/", 'Cookie: a="opaquevalue"; b=opaquevalue',
                  'curl -H "Authorization: opaquevalue x" https://h/KEEP', "log: Cookie: sid=opaquevalue\\nnext KEEP", "{'Cookie': 'sid=opaquevalue'} KEEP"):
            out = redact.redact_text(t)
            self.assertNotIn("opaquevalue", out)
            self.assertEqual("KEEP" in t, "KEEP" in out, out)

    def test_short_user_name_does_not_damage_fields(self):
        with mock.patch.dict(os.environ, {"USERNAME": "zed", "USER": "zed", "LOGNAME": "zed"}):
            self.assertEqual(redact.redact({"zed_tokens": 1, "zed": 2, "a": "zed_tokens=5 by zed"}), {"zed_tokens": 1, "zed": 2, "a": "zed_tokens=5 by <user>"})
        with mock.patch.dict(os.environ, {"USERNAME": "max", "USER": "max", "LOGNAME": "max"}):
            self.assertEqual(redact.redact_text("max retries, C:\\Users\\max\\x"), "max retries, ~\\x")

    def test_counts_code_and_model_names(self):
        self.assertEqual(redact.redact({"get_secret": 3, "reset_password": 2}), {"get_secret": 3, "reset_password": 2})
        for t in ("token = get_token()", 'password = request.form["password"]', "token = load(a, b)", "secret = os.environ['X']"):
            self.assertEqual(redact.redact_text(t), t)
        self.assertEqual(redact.redact_text("ft:gpt-4o-mini:acme:experiment:checkpoint"), "ft:gpt-4o-mini:<org>:experiment:checkpoint")

    def test_surname_and_half_characters(self):
        for t in ("C:\\Users\\John Smith", '{"cwd": "C:\\\\Users\\\\John Smith"}', 'at "C:\\Users\\John Smith" ok'):
            self.assertNotIn("Smith", redact.redact_text(t, identity=False))
        out = redact.redact_bytes(b'{"note": "\\ud800", "password": "example-value"}')
        self.assertEqual(json.loads(out.decode("utf-8")), {"note": "\ud800", "password": "<secret>"})

    def test_linked_folder_is_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d).resolve()
            (root / "secrets").mkdir()
            (root / "secrets" / "backup.txt").write_text("recovery words")
            (root / ".taskrail").mkdir()
            link = root / ".taskrail" / "artifacts"
            try:
                link.symlink_to(root / "secrets", target_is_directory=True)
            except OSError:
                self.skipTest("links need a privilege here")
            for files in (redact.files_under(link, ".taskrail/artifacts"), [(link / "backup.txt", ".taskrail/artifacts/backup.txt")]):
                n = redact.write_bundle(root / "o.tar.gz", files, root, "N.json")
                self.assertEqual((n["included_files"], n["omitted_files"][0]["reason"]), ([], "link"))

    def test_bytes(self):
        self.assertIsNone(redact.redact_bytes(b"\x89PNG\0" + b"x"))
        self.assertClean(redact.redact_bytes(DIRTY.encode("utf-16")).decode())
        self.assertClean(redact.redact_bytes(b"caf\xe9 " + EMAIL.encode()).decode())
        same = b'{"b":1,  "a":2}\r\n'
        self.assertEqual(redact.redact_bytes(same), same)


class EndToEnd(Base):
    """These run the real commands and fail on the code before the change."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.work = pathlib.Path(t.name).resolve() / "ws"
        self.work.mkdir()
        self.env = env(PYTHONPATH=str(ROOT), TASKRAIL_HOME=str(self.work.parent / "home"), PYTHONUTF8="1", TASKRAIL_ZEN="off")
        for k in ("TASKRAIL_SEAL_KEY", "TASKRAIL_SEAL_DIR"):
            self.env.pop(k, None)

    def cli(self, *a, code=0):
        r = subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=self.work, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def task(self):
        self.cli("init", "--name", "privacy")
        (self.work / "out.txt").write_text(DIRTY + "\n" + USEFUL + "\n", encoding="utf-8")
        (self.work / "emit.py").write_text("import json\nt = open('out.txt', encoding='utf-8').read()\nprint(t)\nprint(json.dumps({'k': t}))\n", encoding="utf-8")
        py = pathlib.Path(sys.executable).as_posix()
        self.cli("new", f"Fix login for {EMAIL} in {HOMES['linux']}", "--agent-command", f'"{py}" emit.py', "--check-command", f'"{py}" emit.py', "--max-minutes", "2")
        self.cli("context", "--repo", str(self.work))
        self.cli("run", "--adapter", "shell", "--command", f'"{py}" emit.py')
        self.cli("proof", "--check-acceptance")

    def records(self):
        return {p: p.read_bytes() for p in (self.work / ".taskrail").rglob("*") if p.is_file() and "exports" not in p.parts and p.name != "events.jsonl"}

    def bundle(self, pattern="*.tar.gz"):
        found = sorted((self.work / ".taskrail" / "exports").glob(pattern))
        self.assertEqual(len(found), 1)
        with tarfile.open(found[0]) as tar:
            return {m.name: tar.extractfile(m).read().decode("utf-8") for m in tar.getmembers() if m.isfile()}, tar.getmembers()

    def check_files(self, files, members):
        for name, text in files.items():
            self.assertClean(name + text, name)
            self.assertNotIn(self.work.parent.name, text, name)  # no absolute workspace path
            if name.endswith(".json"):
                json.loads(text)
            if name.endswith(".jsonl"):
                [json.loads(x) for x in text.splitlines()]
        self.assertTrue(any(USEFUL in t for t in files.values()))
        self.assertEqual({(m.uname, m.gname, m.uid) for m in members}, {("", "", 0)})

    def test_task_bundle(self):
        self.task()
        art = next((self.work / ".taskrail" / "task-artifacts").iterdir())
        (art / "shot.png").write_bytes(b"\x89PNG\0" + EMAIL.encode())
        (art / ".env").write_text("X=1")
        before = self.records()
        r = self.cli("export")
        files, members = self.bundle()
        self.check_files(files, members)
        self.assertIn("Redacted copy", r.stdout)
        notice = json.loads(files[".taskrail/EXPORT-NOTICE.json"])
        self.assertTrue(notice["redacted"])
        self.assertIn("Not caught", notice["notice"])
        self.assertEqual({(pathlib.PurePosixPath(o["file"]).name) for o in notice["omitted_files"]}, {"shot.png", ".env"})
        proof = json.loads(files[".taskrail/proof.json"])
        raw = json.loads((self.work / ".taskrail" / "proof.json").read_text(encoding="utf-8"))
        self.assertEqual(proof["acceptance_checks"][0]["return_code"], raw["acceptance_checks"][0]["return_code"])
        self.assertEqual(proof["verification"]["contract_sha"], raw["verification"]["contract_sha"])
        self.assertEqual(self.records(), before)          # private record untouched
        self.assertIn(EMAIL, raw["goal"])                 # and still raw
        self.cli("approve", "--by", "human")              # verification and gate read the raw record after an export
        self.cli("gate", "merge")

    def test_raw_is_explicit_and_warns(self):
        self.task()
        r = self.cli("export", "--raw")
        self.assertIn("NOT redacted", r.stderr)
        files, _ = self.bundle("*raw*")
        self.assertTrue(any(EMAIL in t for t in files.values()))
        self.assertFalse(json.loads(files[".taskrail/EXPORT-NOTICE.json"])["redacted"])

    def test_issue_comment_markdown(self):
        self.task()
        self.cli("github", "issue", "export")
        safe = next((self.work / ".taskrail" / "exports").glob("*.md"))
        text = safe.read_text(encoding="utf-8")
        self.cli("github", "issue", "export", "--raw")  # a raw copy never takes the place of the redacted one
        self.assertEqual(safe.read_text(encoding="utf-8"), text)
        self.assertClean(text)
        self.assertIn("Redacted copy", text)
        self.assertIn("- Acceptance: `1 total, 1 passed", text)

    def test_dispatch_bundle(self):
        self.cli("init", "--name", "privacy")
        (self.work / "out.txt").write_text(DIRTY + "\n" + USEFUL + "\n", encoding="utf-8")
        cmd = f"\"{pathlib.Path(sys.executable).as_posix()}\" -c \"print(open('out.txt', encoding='utf-8').read())\""
        self.cli("new", "dispatch", "--agent-command", cmd, "--max-minutes", "2")
        self.cli("context", "--repo", str(self.work))
        self.cli("adapters", "add", "emit", "--command", cmd)
        self.cli("policy", "set", "--allow-queue-dispatch")
        receipt = json.loads(self.cli("queue", "dispatch", "--json").stdout)
        out = json.loads(self.cli("queue", "dispatches", "export", receipt["receipt_path"], "--json").stdout)
        self.assertTrue(out["redacted"])
        files, members = self.bundle()
        self.check_files(files, members)
        self.assertIn("Not caught", files[out["manifest_path"]])
        raw = json.loads(self.cli("queue", "dispatches", "export", receipt["receipt_path"], "--raw", "--json").stdout)
        self.assertNotEqual(raw["export_path"], out["export_path"])
        rows = json.loads(self.cli("queue", "dispatches", "exports", "list", "--json").stdout)["exports"]
        self.assertEqual({r["dispatch_id"] for r in rows}, {out["dispatch_id"]})
        self.assertEqual(len(rows), 2)


class Reports(Base):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = pathlib.Path(t.name)
        p = mock.patch.dict(os.environ, env(TASKRAIL_HOME=str(self.dir / "home"), TASKRAIL_IMPACT_HOME=str(self.dir / "impact")))
        p.start()
        self.addCleanup(p.stop)

    def quiet(self, fn, *a):
        o, e = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
            self.assertEqual(fn(*a), 0)
        return o.getvalue(), e.getvalue()

    def audit(self, *extra):
        src = self.dir / "t"
        src.mkdir(exist_ok=True)
        row = {"type": "assistant", "timestamp": "2026-12-01T00:00:00Z", "sessionId": "s", "requestId": "r", "message": {
            "id": "m", "role": "assistant", "model": "ft:base:acme-corp:x", "usage": {"input_tokens": 5, "output_tokens": 7}, "content": [{"type": "text", "text": "needle"}]}}
        (src / "s.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        std = self.quiet(audit.main, [str(src), "--out", str(self.dir / "o"), "--title", f"Audit for {EMAIL}", "--tag", f"{HOMES['linux']}=needle", *extra])
        return (self.dir / "o" / "audit.md").read_text(encoding="utf-8"), (self.dir / "o" / "audit.json").read_text(encoding="utf-8"), std

    def test_audit(self):
        md, js, _ = self.audit()
        res = json.loads(js)
        for text in (md, js):
            self.assertClean(text)
            self.assertNotIn("acme-corp", text)
            self.assertIn("Not caught", text)
        self.assertEqual(res["overall"]["tokens"]["output"], 7)
        self.assertEqual(len(res["by_tag"]), 1)

    def test_audit_raw(self):
        md, _, (_, err) = self.audit("--raw")
        self.assertIn(EMAIL, md)
        self.assertIn("NOT redacted", err)

    def saving(self):
        impact.add_saving("k", "2026-12-01", "2026-12-02", 10, 4, method=DIRTY, limitations=HOMES["windows"])

    def test_savings_report(self):
        self.saving()
        raw = impact.receipts_path().read_bytes()
        rep = impact.build_report(manual=impact.manual_entry("2026-12-01", "2026-12-03", 5, "actual", DIRTY))
        self.assertClean(json.dumps(rep))
        self.assertEqual(rep["items"][0]["net_usd"], 6)
        self.assertEqual(impact.receipts_path().read_bytes(), raw)

    def test_stats_export(self):
        self.saving()
        f = self.dir / "r.json"
        self.quiet(impact_cli.stats_main, ["--export", str(f)])
        self.assertClean(f.read_text(encoding="utf-8"))
        self.assertIn("Not caught", json.loads(f.read_text(encoding="utf-8"))[-1]["notice"])
        _, err = self.quiet(impact_cli.stats_main, ["--export", str(f), "--raw"])
        self.assertIn(EMAIL, f.read_text(encoding="utf-8"))
        self.assertIn("NOT redacted", err)

    def optimize(self, *extra, via_cli=True):
        """Private text in every field optimize reads; returns every output form, and the raw inputs' folder."""
        d = self.dir / "logs"
        now = "2026-12-01T00:%02d:00Z"
        dirty = [*SECRETS.values(), f"password={PASSWORD}", EMAIL, *HOMES.values(), PEM, f"model by {USER} on {HOST}", "ft:base:acme-corp:x"]
        claude, codex, oc = d / "claude" / HOMES["linux"].replace("/", "-"), d / "codex" / EMAIL, d / "openclaw" / USER / "sessions"
        for p in (claude, codex, oc):
            p.mkdir(parents=True, exist_ok=True)
        jsonl = lambda rows: "\n".join(json.dumps(r) for r in rows) + "\n"
        rows = []
        for i, x in enumerate(dirty * 2):
            use = [{"type": "tool_use", "id": f"u{i}{k}", "name": n, "input": {"goal": DIRTY}} for k, n in enumerate((x, "Bash", f"tool-{EMAIL}"))]
            rows.append({"type": "assistant", "sessionId": DIRTY, "cwd": HOMES["windows"], "timestamp": now % i, "message": {
                "id": f"m{i}", "model": x if i % 2 else "claude-opus-5-5 " + x, "usage": {"input_tokens": 9000, "output_tokens": 10}, "content": [{"type": "text", "text": DIRTY}, *use]}})
            rows.append({"type": "user", "timestamp": now % i, "message": {"content": [{"type": "tool_result", "tool_use_id": f"u{i}0", "content": DIRTY * 60}]}})
        (claude / f"{USER}.jsonl").write_text(jsonl(rows), encoding="utf-8")
        call = lambda n: {"type": "response_item", "payload": {"type": "function_call", "name": n, "arguments": DIRTY}}
        count = lambda i: {"type": "event_msg", "timestamp": now % i, "payload": {"type": "token_count", "info": {"total_token_usage": {"total_tokens": i + 1}, "last_token_usage": {"input_tokens": 50, "output_tokens": 5}}}}
        (codex / f"rollout-{HOST}.jsonl").write_text(jsonl([{"type": "session_meta", "payload": {"cwd": HOMES["macos"], "source": DIRTY}}, {"type": "turn_context", "payload": {"model": dirty[0]}},
            *(r for i in range(20) for r in (call(f"mcp__{HOST}__x"), call(dirty[1]), count(i)))]), encoding="utf-8")
        (oc / "s.jsonl").write_text(jsonl([{"timestamp": now % 1, "message": {"model": x, "usage": {"input": 5, "output": 5}}} for x in dirty]), encoding="utf-8")
        files = {"ledger": [{"kind": "settle", "id": str(i), "model": x, "label": x, "tag": DIRTY, "ts": now % i, "in": 5, "out": 5, "usd": 0.1} for i, x in enumerate(dirty)],
                 "external": [{"ts": now % i, "provider": x, "kind": x, "request": DIRTY, "cost_usd": 3, "status": x} for i, x in enumerate(dirty * 2)],
                 "comparison": [{"arm": a, "success": True, "usd": u} for a, u in ((f"native {EMAIL}", 1), (f"arm {HOMES['linux']} {dirty[3]}", 2))]}
        args = ["--claude-dir", str(d / "claude"), "--codex-dir", str(d / "codex"), "--openclaw-dir", str(d / "openclaw")]
        for k, v in files.items():
            (d / f"{k}.jsonl").write_text(jsonl(v), encoding="utf-8")
            args += [f"--{k}", str(d / f"{k}.jsonl")]
        args += ["--period", "all", "--top", "20", "--cache-dir", str(self.dir / "cache"), "--out", str(self.dir / "a.md"), "--receipt", str(self.dir / "b.json"), *extra]
        out = {}
        for form in ([], ["--json"]):
            if via_cli:
                cmd = [sys.executable, "-m", "taskrail.cli", "optimize"]
            else:  # the skill's script copied somewhere without the package
                alone = self.dir / "alone"
                alone.mkdir(exist_ok=True)
                (alone / "assess.py").write_bytes((ROOT / "taskrail" / "data" / "optimize_assess.py").read_bytes())
                (alone / "taskrail.py").write_text("")  # hides an installed package
                cmd = [sys.executable, str(alone / "assess.py")]
            e = {**os.environ, "PYTHONUTF8": "1"}
            e.pop("PYTHONPATH", None)
            r = subprocess.run([*cmd, *args, *form], cwd=ROOT if via_cli else self.dir, env=e, capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            out["json" if form else "text"], out["stderr"] = r.stdout, r.stderr
        return {**out, "out": (self.dir / "a.md").read_text(encoding="utf-8"), "receipt": (self.dir / "b.json").read_text(encoding="utf-8")}

    def check_optimize(self, out):
        for form in ("text", "json", "out", "receipt"):
            self.assertClean(out[form], form)
            self.assertNotIn("acme-corp", out[form], form)
            self.assertIn("before sharing", out[form], form)
        res, rec = json.loads(out["json"]), json.loads(out["receipt"])
        self.assertEqual(rec["calls"], res["calls"])
        self.assertGreater(res["calls"], 50)
        self.assertGreater(len(rec["models"]), 1)
        self.assertLessEqual({"polling", "native"}, {o["key"] for o in res["opportunities"]})  # the findings that quote names
        self.assertIn("Bash x", out["text"])

    def test_optimize(self):
        self.check_optimize(self.optimize())

    def test_optimize_script_without_the_package(self):
        self.check_optimize(self.optimize(via_cli=False))

    def test_optimize_raw(self):
        out = self.optimize("--raw")
        self.assertIn(EMAIL, out["receipt"])
        self.assertIn("NOT redacted", out["stderr"])

    def test_resources_is_a_display_and_writes_no_report(self):
        """`resources` shows names as recorded (documented as private); nothing it writes leaves the TaskRail home."""
        from taskrail import resources
        led = self.dir / "led.jsonl"
        led.write_text(json.dumps({"kind": "settle", "id": "1", "model": f"m-{EMAIL}", "label": DIRTY, "ts": "2026-12-01T00:00:00Z", "in": 5, "out": 5, "usd": 0.1}) + "\n", encoding="utf-8")
        before = {p for p in self.dir.rglob("*")}
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(io.StringIO()):
            resources.main(["ingest", "--ledger", str(led)])
            for f in ("footer", "compact", "detailed", "json"):
                resources.main(["report", "--format", f, "--since", "2026-11-01"])
            resources.main(["explain"])
        for s in (*SECRETS.values(), PASSWORD, "MIIBsynthetic"):  # labels and task text are not displayed
            self.assertNotIn(s, o.getvalue())
        self.assertTrue(all((self.dir / "home") in (p, *p.parents) for p in set(self.dir.rglob("*")) - before))

    def test_benchmark_records(self):
        self.assertClean(json.dumps(prooflab.sanitize({"notes": DIRTY, HOMES["macos"]: PEM})))
        self.assertTrue(prooflab.scan_private({"notes": f"password={PASSWORD}"}))
        self.assertClean(json.dumps(prooflab.sanitize({"contributor": USER})))


if __name__ == "__main__":
    unittest.main()
