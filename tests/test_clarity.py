"""What a first-time user reads: how a worker ended, one verdict everywhere, the next step, and no key sent to a guessed address."""
from __future__ import annotations

import contextlib, http.server, io, json, os, re, shutil, subprocess, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

from taskrail import onboard, router

ROOT = Path(__file__).resolve().parents[1]
PY = '"' + sys.executable.replace("\\", "/") + '"'
HIDE = {"creationflags": 0x08000000} if os.name == "nt" else {}


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name).resolve() / "p"
        self.d.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        self.env.update(PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8", TASKRAIL_HOME=str(self.d.parent / "home"), TASKRAIL_ZEN="off")

    def tr(self, *args, code=None, **env):
        r = subprocess.run([sys.executable, "-m", "taskrail.cli", *args], cwd=self.d, env={**self.env, **env}, capture_output=True, text=True, encoding="utf-8", **HIDE)
        if code is not None:
            self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def script(self, name, text):
        (self.d / name).write_text(text, encoding="utf-8")
        return f"{PY} {name}"

    def new(self, *args):
        if not (self.d / ".taskrail").exists():
            self.tr("init", "--name", "p", code=0)
        self.tr("new", "goal", *args, code=0)

    def run_worker(self, text, code=0, **env):
        return self.tr("run", "--adapter", "shell", "--command", self.script("w.py", text), code=code, **env)

    def verdict(self):
        status = json.loads(self.tr("status", "--json", code=0).stdout)
        row = next(t for t in json.loads(self.tr("tasks", "list", "--json", code=0).stdout)["tasks"] if t["active"])
        self.assertEqual((status["verdict"], status["next_step"]), (row["verdict"], row["next_step"]))
        text = self.tr("status").stdout
        self.assertIn(f"verdict: {status['verdict']}\nnext: {status['next_step']}", text)
        self.assertIn(f"[{row['verdict']}]", self.tr("tasks", "list").stdout)
        return status["verdict"], status["next_step"]


class HowTheWorkerEnded(Project):
    def test_crash_names_the_error_without_the_key(self):
        self.new("--check-command", self.script("c.py", "raise SystemExit(1)"))
        out = self.run_worker("import os\nraise ValueError('no server for ' + os.environ['MY_VALUE_COPY'])", code=2,
                              DEMO_API_KEY="plain-looking-value-77", MY_VALUE_COPY="plain-looking-value-77", TASKRAIL_ENV_KEEP="MY_VALUE_COPY").stdout
        self.assertIn("Worker CRASHED (exit 1): ValueError: no server for <secret>. Full error: ", out)
        self.assertNotIn("blocked", out)
        word, step = self.verdict()
        self.assertEqual(word, "crashed")
        self.assertIn("ValueError: no server for", step)
        self.assertNotIn("plain-looking-value-77", out + step)

    def test_time_limit_is_named(self):
        self.new("--max-minutes", "0.02", "--check-command", self.script("c.py", ""))
        out = self.run_worker("import time; time.sleep(30)", code=2).stdout
        self.assertIn("Worker STOPPED: time limit of 1.2 s reached", out)
        self.assertNotIn("killed", out)
        self.assertEqual(self.verdict()[0], "stopped")

    def test_success_is_not_called_idle_and_state_names_stay(self):
        self.new("--check-command", self.script("c.py", ""))
        self.assertIn("Worker finished (exit 0). Not checked yet. Next: taskrail proof --check-acceptance", self.run_worker("open('x','w')").stdout)
        self.assertEqual(json.loads(self.tr("status", "--json").stdout)["state"], "idle")
        self.assertEqual(self.verdict(), ("not verified", "taskrail proof --check-acceptance"))


class OneVerdict(Project):
    def test_failed_optional_check_blocks_nothing_and_is_named_everywhere(self):
        self.new("--deliverable", "a.txt", "--check-command", self.script("ok.py", ""), "--optional-check", "cmd:" + self.script("bad.py", "raise SystemExit('no b.txt')"))
        self.run_worker("open('a.txt','w').write('a')")
        proof = self.tr("proof", "--check-acceptance", "--strict", code=0).stdout
        self.assertRegex(proof, r"\nVerification: verified, with 1 optional check failed: .*no b\.txt.*\(does not block approval\)")
        verify = self.tr("verify", code=0).stdout
        self.assertIn("next: accept", verify); self.assertIn("1 optional check failed", verify)
        self.assertIn("optional check failed (does not block approval)", self.tr("review", "--strict", code=0).stdout)
        self.assertEqual(self.verdict()[0], "verified, 1 optional failed")
        self.tr("approve", "--by", "me", code=0)

    def test_failed_required_check_still_blocks_all(self):
        self.new("--deliverable", "a.txt", "--check-command", self.script("bad.py", "raise SystemExit('wrong')"), "--optional-check", "cmd:" + self.script("ok.py", ""))
        self.run_worker("open('a.txt','w').write('a')")
        self.assertIn("Verification: failed", self.tr("proof", "--check-acceptance", "--strict", code=1).stdout)
        self.tr("verify", code=1)
        self.tr("review", "--strict", code=1)
        self.assertIn("failing check", self.tr("approve", "--by", "me", code=1).stderr)
        # a proof packet that calls the required check optional changes nothing: the frozen contract decides
        for p in self.d.glob(".taskrail/**/proof.json"):
            packet = json.loads(p.read_text(encoding="utf-8"))
            for row in packet["acceptance_checks"]:
                row["mandatory"] = False
            packet["policy"]["status"] = "pass"
            p.write_text(json.dumps(packet), encoding="utf-8")
        self.tr("approve", "--by", "me", code=1)

    def test_two_checks_with_one_name_keep_their_own_results(self):
        cmd = lambda name, text: "cmd:" + self.script(name, text)  # both are named after the program
        for required, optional, word in (("raise SystemExit(1)", "", "failed"), ("", "raise SystemExit(1)", "verified")):
            self.new("--deliverable", "r.py", "--check", cmd("r.py", required), "--optional-check", cmd("o.py", optional))
            self.run_worker("print(1)")
            self.assertIn("Verification: " + word, self.tr("proof", "--check-acceptance").stdout)
            self.assertEqual(self.tr("verify").returncode, 0 if word == "verified" else 1)

    def test_checks_pass_but_worker_failed_is_explained_by_all(self):
        self.new("--deliverable", "a.txt", "--check-command", self.script("ok.py", ""))
        self.run_worker("open('a.txt','w').write('a'); raise SystemExit(3)", code=2)
        why = "the last worker ended with exit code 3"
        self.assertIn(f"strict verification did not pass: the checks pass, but {why}", self.tr("proof", "--check-acceptance", "--strict", code=1).stderr)
        self.assertIn(why, self.tr("verify", code=0).stdout)
        self.assertIn("worker_return_code_zero", self.tr("approve", "--by", "me", code=1).stderr)


class VerdictAndNextStep(Project):
    def test_words(self):
        check = self.script("c.py", "import pathlib\nassert pathlib.Path('a.txt').read_text()=='a', 'a.txt is wrong'")
        self.new("--deliverable", "a.txt", "--max-tokens", "100", "--check-command", check)
        self.assertEqual(self.verdict()[0], "not started")
        report = "import json,os; json.dump({'tokens': %d}, open(os.environ['TASKRAIL_USAGE_FILE'],'w')); open('a.txt','w').write(%r); print(1)"
        self.run_worker(report % (50, "b"))
        self.assertEqual(self.verdict()[0], "not verified")
        self.tr("proof", "--check-acceptance", code=0)
        word, step = self.verdict()
        self.assertEqual(word, "failed"); self.assertIn("a.txt is wrong", step); self.assertIn("run it again", step)
        self.run_worker(report % (70, "a"))
        self.assertEqual(self.verdict()[0], "not verified, over budget")  # the failure was about older work
        self.tr("proof", "--check-acceptance", code=0)
        word, step = self.verdict()
        self.assertEqual(word, "verified, over budget"); self.assertIn("taskrail approve --by NAME", step)
        self.tr("approve", "--by", "me", code=0)
        self.assertIn("approved", self.verdict()[1])
        (self.d / "a.txt").write_text("changed", encoding="utf-8")
        self.assertEqual(self.verdict()[0], "not verified, over budget")

    def test_refused_and_partly_done(self):
        self.new("--deliverable", "a.txt", "--max-tokens", "10", "--check-command", self.script("ok.py", ""), "--check-command", self.script("bad.py", "raise SystemExit('b is missing')"))
        self.run_worker("import json,os; json.dump({'tokens': 10}, open(os.environ['TASKRAIL_USAGE_FILE'],'w')); open('a.txt','w')")
        self.tr("proof", "--check-acceptance", code=0)
        self.assertEqual(self.verdict()[0], "partly done, 1 of 2 checks passed")
        self.new("--max-tokens", "0", "--check-command", "true")
        self.run_worker("", code=2)
        word, step = self.verdict()
        self.assertEqual(word, "refused"); self.assertIn("token budget exhausted", step)


class ContextMadeByRun(Project):
    def test_missing_list_is_made_once_and_never_replaced(self):
        self.new("--check-command", self.script("c.py", ""))
        self.assertRegex(self.run_worker("print(1)").stdout, r"(?m)^No context list yet: created one \(\d+ files\)\.$")
        lists = {p: p.read_bytes() for p in self.d.glob(".taskrail/**/context.json")}
        self.assertTrue(lists)
        (self.d / "later.txt").write_text("x", encoding="utf-8")
        self.assertNotIn("context list", self.run_worker("print(1)").stdout)
        self.assertEqual(lists, {p: p.read_bytes() for p in lists})

    def test_a_changed_contract_is_still_refused(self):
        self.new("--check-command", self.script("c.py", ""))
        for p in self.d.glob(".taskrail/tasks/*.json"):
            task = json.loads(p.read_text(encoding="utf-8")); task["acceptance_checks"] = []
            p.write_text(json.dumps(task), encoding="utf-8")
        r = self.run_worker("open('ran','w')", code=1)
        self.assertIn("Refusing to dispatch", r.stderr); self.assertFalse((self.d / "ran").exists())
        self.assertFalse(list(self.d.glob(".taskrail/**/context.json")))


class Provider(http.server.BaseHTTPRequestHandler):
    status, reply, seen = 401, "", []

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        Provider.seen.append(self.path)
        self.send_response(Provider.status); self.end_headers(); self.wfile.write(Provider.reply.encode())

    def log_message(self, *a):
        pass


class RouterMessages(unittest.TestCase):
    KEY = "test-value-1234567890"
    PRICE = {"in": 1, "cached": 0.1, "out": 1}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        (self.d / "t.md").write_text("do it", encoding="utf-8")
        with mock.patch("socket.getfqdn", lambda *a: "localhost"):  # this lookup takes 35 seconds on some Macs
            srv = http.server.HTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close); self.addCleanup(srv.shutdown)
        self.url, Provider.seen, Provider.status, Provider.reply = f"http://127.0.0.1:{srv.server_port}", [], 401, ""

    def config(self, account=None, **top):
        acct = {"provider": "anthropic", "base_url": self.url, "api_key_env": "RELAY_KEY", **(account or {})}
        cfg = {"tiers": {"cheap": "m"}, "usd_per_1m": {"m": self.PRICE}, "accounts": {"relay": {k: v for k, v in acct.items() if v is not None}}, **top}
        (self.d / "router.json").write_text(json.dumps(cfg), encoding="utf-8")

    def go(self, main, *argv):
        out = io.StringIO(); out.reconfigure = lambda **k: None
        env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        with mock.patch.dict(os.environ, {**env, "TASKRAIL_HOME": str(self.d), "RELAY_KEY": self.KEY, "no_proxy": "127.0.0.1"}, clear=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch.object(sys, "argv", ["x", *argv]):
            try:
                rc = main()
            except SystemExit as ex:
                rc = ex.code
                if isinstance(rc, str):
                    print(rc); rc = 1
        self.assertNotIn(self.KEY, out.getvalue())
        return rc, out.getvalue()

    def router(self):
        return self.go(router.main, "--root", str(self.d), "--task", str(self.d / "t.md"))

    def onboard(self):
        return self.go(onboard.main)[1]

    def test_unknown_settings_send_nothing(self):
        sent = mock.Mock(side_effect=AssertionError("a request was made"))
        for account, top, named in (({"provider": None}, {}, "'base_url'"), ({"base_ur": "x"}, {}, "'base_ur' (did you mean 'base_url'?)"),
                                    ({}, {"defualt_account": "relay"}, "'defualt_account'"), ({}, {"usd_per_1m": {"m": {**self.PRICE, "cache_wrte": 1}}}, "'cache_wrte'")):
            self.config(account, **top)
            with mock.patch("urllib.request.urlopen", sent):
                rc, out = self.router()
            self.assertEqual(rc, 1, out); self.assertIn(named, out); self.assertIn("nothing was sent", out)
            sent.assert_not_called()
            shown = self.onboard()
            self.assertIn(named, shown); self.assertNotIn("ready", shown); self.assertNotIn("[ OK ]", shown)

    def test_the_example_and_every_documented_account_stay_valid(self):
        from taskrail import codexpro, routerconfig
        cfg = json.loads((ROOT / "taskrail" / "data" / "router.example.json").read_text(encoding="utf-8"))
        cfg["accounts"]["pro"] = codexpro.router_account()
        cfg["accounts"]["noted"] = {"note": "x", "_why": "y"}
        self.assertEqual(routerconfig.problems(cfg), [])

    def test_provider_errors_are_one_sentence(self):
        self.config()
        Provider.reply = json.dumps({"error": {"message": "Incorrect key " + self.KEY}})
        for status, say in ((401, "refused the key of account 'relay' (HTTP 401). Check the variable RELAY_KEY"), (403, "HTTP 403"), (404, "model m (HTTP 404"),
                            (429, "no credit left (HTTP 429)"), (500, "Repeat the run in a while"), (400, "HTTP 400"), (200, "did not answer like a model provider")):
            Provider.status = status
            if status == 200:
                Provider.reply = "<html>"
            rc, out = self.router()
            self.assertEqual(rc, 1); self.assertIn(say, out); self.assertNotIn("Traceback", out)
            self.assertEqual(len(out.strip().splitlines()), 1, out)
        self.config({"base_url": "http://127.0.0.1:1"})
        rc, out = self.router()
        self.assertEqual(rc, 1); self.assertIn("could not be reached", out); self.assertNotIn("Traceback", out)

    def test_onboard_is_ready_only_when_the_router_would_run(self):
        self.config()
        self.assertIn("All lanes are ready.", self.onboard()); self.assertIn("address : 127.0.0.1", self.onboard())
        for account, top, why in (({}, {"usd_per_1m": {}}, "no price"), ({}, {"tiers": {}}, "no model is set"), ({"limit": "usd"}, {}, "credit_usd"),
                                  ({"limit": "usd", "credit_usd": 0.000001}, {}, "credit exhausted"), ({"limit": "daily_token_cap"}, {}, "daily_token_cap"),
                                  ({"limit": "usd", "credit_usd": 5, "expires": "2020-01-01"}, {}, "expired"), ({"disabled": True}, {}, "nothing to run on"),
                                  ({}, {"default_account": "other"}, "default_account 'other'")):
            self.config(account, **top)
            shown = self.onboard()
            self.assertIn(why, shown); self.assertNotIn("All lanes are ready", shown)
        self.assertEqual(Provider.seen, [])


class ReviewFindings(Project):
    def verified(self, *args):
        self.new("--check-command", self.script("ok.py", ""), *args)
        self.run_worker("print(1)")
        self.tr("proof", "--check-acceptance", code=0)

    def inside(self, function, *args, **kwargs):
        """Run a command in this process, in the project folder."""
        out, before = io.StringIO(), os.getcwd()
        os.chdir(self.d)
        try:
            with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = function(*args, **kwargs)
        finally:
            os.chdir(before)
        return code, out.getvalue()

    def test_a_file_changed_during_the_listing_is_not_verified(self):
        from taskrail import cli, verify
        self.script("w.py", "print(1)")
        self.verified()
        self.tr("new", "second", "--check-command", self.script("ok.py", ""), code=0)
        self.run_worker("print(1)"); self.tr("proof", "--check-acceptance", code=0)
        self.assertEqual(self.tr("tasks", "list").stdout.count("[verified]"), 2)
        real, calls = verify.workspace_digest, []

        def digest(root):
            result = real(root)
            calls.append(1)
            if len(calls) == 1:
                (self.d / "ok.py").write_text("changed = 1", encoding="utf-8")
            return result
        with mock.patch.object(verify, "workspace_digest", digest):
            out = self.inside(cli.main, ["tasks", "list"])[1]
        # what was read before the change may say verified only for the task whose files were read then; here both are read again
        self.assertEqual(out.count("[not verified]"), 2, out)

    def test_a_stale_result_is_never_called_verified(self):
        from taskrail import verdict, verify
        task = {"id": "t", "execution": {"state": "proof_ready"}, "verification": {"checked_at": "2026-01-01T00:00:00Z"}}
        stale = {"status": "verified", "fresh": False, "reasons": ["files changed"], "record": {"checks": []}}
        with mock.patch.object(verify, "current_state", return_value=stale):
            word, step = verdict.of(self.d, self.d, task, {})
        self.assertEqual(word, "not verified"); self.assertIn("files changed", step)

    def test_a_key_taskrail_never_saw_is_not_repeated(self):
        for key in ("9fK2xQ7vLm3TzR8wYb1C", "0123456789abcdef0123456789abcdef", "QmFzZTY0U2VjcmV0VmFsdWU9PQ==", "sk-" + "Ab1" * 10, "abcdefghijklmnopqrstuvwxyzabcdefgh"):
            self.new("--check-command", self.script("ok.py", ""))
            (self.d / "own.key").write_text(key, encoding="utf-8")
            r = self.run_worker("raise ValueError('login failed for ' + open('own.key').read())", code=2)
            self.assertIn("Worker CRASHED (exit 1): ValueError: login failed for", r.stdout)
            status = self.tr("status").stdout + self.tr("status", "--json").stdout + self.tr("tasks", "list").stdout
            self.assertNotIn(key, r.stdout + r.stderr + status)
        from taskrail.verdict import error_line
        plain = "ModuleNotFoundError: No module named 'my_company_internal_helpers'"
        self.assertEqual(error_line("", plain), plain)

    def test_a_policy_that_counts_optional_checks_is_named_everywhere(self):
        self.tr("init", "--name", "p", code=0); self.tr("policy", "set", "--disallow-pending-manual-checks", code=0)
        self.verified("--optional-check", "look at it")
        why = "1 pending manual check(s) are not allowed"
        self.assertIn(why, self.tr("proof", "--check-acceptance", "--strict", code=1).stderr)
        self.assertIn(why, self.tr("verify", code=0).stdout)
        self.assertIn(why, self.tr("status").stdout)
        self.assertIn(why, self.tr("approve", "--by", "me", code=1).stderr)

    def test_old_json_counts_keep_their_meaning(self):
        self.verified("--optional-check", "cmd:" + self.script("bad.py", "raise SystemExit(1)"))
        packet = json.loads((self.d / ".taskrail" / "proof.json").read_text(encoding="utf-8"))
        seen = packet["policy"]["observed"]
        self.assertEqual((seen["acceptance_failures"], seen["required_acceptance_failures"], packet["policy"]["status"]), (1, 0, "pass"))
        review = json.loads(self.tr("review", "--json", "--strict", code=0).stdout)
        self.assertEqual((review["checks"]["failed"], review["checks"]["blocking"], len(review["failures"])), (1, 0, 1))
        self.assertIs(review["failures"][0]["mandatory"], False)

    def test_a_lost_active_task_marker_does_not_hide_the_result(self):
        from taskrail import cli
        self.new("--check-command", self.script("ok.py", ""))
        real = cli.append_event

        def lost(root, event, *rest, **kw):
            real(root, event, *rest, **kw)
            if event == "worker_finished":  # the run is stored; now the marker goes
                for name in ("active-task", "task.json"):
                    (self.d / ".taskrail" / name).unlink()
        with mock.patch.object(cli, "append_event", lost):
            code, out = self.inside(cli.main, ["run", "--adapter", "shell", "--command", self.script("w.py", "raise SystemExit('broken')")])
        self.assertEqual(code, 2); self.assertIn("Worker CRASHED (exit 1): broken", out); self.assertIn("proof --task task-", out)


class RouterReviewFindings(RouterMessages):
    # the inherited tests run once, in RouterMessages
    test_unknown_settings_send_nothing = test_the_example_and_every_documented_account_stay_valid = None
    test_provider_errors_are_one_sentence = test_onboard_is_ready_only_when_the_router_would_run = None

    def test_a_part_of_the_key_in_the_providers_text_is_not_repeated(self):
        self.config()
        Provider.status = 400
        for text in ("cannot use " + self.KEY[3:12], "Bad API key ending in 7890", "authentication: xyzzy"):
            Provider.reply = json.dumps({"error": {"message": text}})
            rc, out = self.router()
            self.assertEqual(rc, 1); self.assertIn("HTTP 400", out); self.assertNotIn("It said", out)
        Provider.reply = json.dumps({"error": {"message": "max_tokens is too large"}})
        self.assertIn("It said: max_tokens is too large", self.router()[1])

    def test_a_refused_key_starts_no_check_and_no_dearer_tier(self):
        self.config(); cfg = json.loads((self.d / "router.json").read_text()); cfg["tiers"]["mid"] = "m"
        (self.d / "router.json").write_text(json.dumps(cfg))
        for status in (401, 429):
            Provider.status, Provider.seen = status, []
            rc, out = self.go(router.main, "--root", str(self.d), "--task", str(self.d / "t.md"), "--accept-cmd", "echo x > checked; exit 1", "--escalate-tier", "mid")
            self.assertEqual((rc, len(Provider.seen)), (1, 1), out); self.assertFalse((self.d / "checked").exists())

    def test_policy_routing_sees_the_provider_error_itself(self):
        import urllib.error
        from taskrail import pools
        self.config(policy={"cheap": ["relay"]})
        seen, real = [], router.run_api

        def run_api(ag, a):
            try:
                return real(ag, a)
            except urllib.error.HTTPError as ex:
                seen.append(ex.code)
                raise
        for status in (401, 429, 500):
            Provider.status = status
            with mock.patch.object(router, "run_api", run_api):
                rc, out = self.router()
            self.assertEqual(rc, 1); self.assertNotIn("Traceback", out)
            # a CLI lane that is itself a router is judged by this text: 401 = login, 429 = limit, 500 = neither
            self.assertEqual((pools.looks_auth_failure(1, out), pools.looks_limited(1, out)), (status == 401, status == 429), out)
        self.assertEqual(seen, [401, 429, 500])

    def test_odd_values_are_named_not_a_traceback(self):
        ok = {"m": self.PRICE}
        cases = [({}, {"usd_per_1m": [1]}, "usd_per_1m"), ({}, {"usd_per_1m": {"m": 5}}, "price of 'm'"), ({}, {"usd_per_1m": {"m": {**self.PRICE, "in": "1"}}}, "price of 'm'"),
                 ({"tiers": ["x"]}, {}, "'tiers'"), ({}, {"tiers": {"cheap": ["m"]}}, "'tiers'"), ({"base_url": "http://[broken"}, {}, "'base_url'"), ({"base_url": 5}, {}, "'base_url'"),
                 ({"provider": ["openai"]}, {}, "'provider'"), ({"limit": "usd", "credit_usd": "many"}, {}, "'credit_usd'"), ({"limit": "usd", "credit_usd": 5, "expires": "soon"}, {}, "'expires'"),
                 ({"api_key_env": ["RELAY_KEY"]}, {}, "'api_key_env'"), ({}, {"daily_token_cap": {"m": "x"}}, "daily_token_cap"), ({}, {"policy": ["relay"]}, "'policy'"),
                 ({"kind": "cli", "cmd": "codex"}, {}, "'cmd'")]
        for account, top, named in cases:
            with self.subTest(named=named, account=account, top=top):
                self.config(account, **{"usd_per_1m": ok, **top})
                for rc, out in (self.router(), self.go(onboard.main), self.go(onboard.main, "--json")):
                    self.assertIn(named, out); self.assertNotIn("Traceback", out); self.assertNotIn("ready.", out)
        self.assertEqual(Provider.seen, [])

    def test_the_allowed_settings_cover_every_lookup_in_the_code(self):
        from taskrail import routerconfig
        look = lambda names, text: set(re.findall(r"(?<![\w.])(?:%s)(?:\.get\(|\[)\"(\w+)\"" % names, text))
        read = lambda n: (ROOT / "taskrail" / f"{n}.py").read_text(encoding="utf-8")
        accounts, top = set(), set()
        for n in ("router", "routing", "pools", "onboard", "bounded"):
            accounts |= look(r"acct|self\.acct|ra", read(n)); top |= look(r"cfg|self\.models", read(n))
        lanes = read("onboard"); accounts |= look("a", lanes[lanes.index("def refusals"):lanes.index("def main")])
        budget = read("router"); accounts |= look("a", budget[budget.index("    def check("):budget.index("    def report_usage")])
        ledger = read("resources"); accounts |= look("ra", ledger[ledger.index("def ingest_ledger"):ledger.index("def ingest_receipts")])
        top |= look("cfg", read("taskclass"))
        economics = read("resources"); top |= look("cfg", economics[economics.index("def apply_economics"):economics.index("def expand_paths")])
        self.assertGreater(len(accounts), 30); self.assertGreater(len(top), 12)
        self.assertEqual((accounts - routerconfig.ACCOUNT, top - routerconfig.TOP), (set(), set()))

    def test_only_the_price_keys_the_cost_code_indexes_are_required(self):
        from taskrail import routerconfig
        ag = object.__new__(router.Agent); ag.price = {"in": 1, "cached": 1, "out": 1}
        self.assertGreater(ag.usd(10, 0, 1, 5), 0)
        for key in ag.price.copy():
            price = {k: v for k, v in self.PRICE.items() if k != key}
            ag.price = price
            self.assertRaises(KeyError, ag.usd, 10, 0, 1)
            self.assertIn(repr(key), routerconfig.model_problems({"tiers": {"cheap": "m"}, "usd_per_1m": {"m": price}}, {})[0])

    def test_an_account_kind_that_worked_still_works(self):
        from taskrail import routerconfig
        self.assertEqual(routerconfig.problems({"accounts": {"a": {"kind": "metered", "api_key_env": "K"}}}), [])


class ReadmeExample(Project):
    def test_typed_as_it_stands(self):
        block = (ROOT / "README.md").read_text(encoding="utf-8").split("\nBy hand, ", 1)[1].split("```console\n", 1)[1].split("```", 1)[0]
        steps = []
        for line in block.splitlines():
            if line.startswith("$ "):
                steps.append((line[2:], []))
            else:
                steps[-1][1].append(line)
        self.assertGreater(len(steps), 5)
        bin_ = self.d.parent / "bin"; bin_.mkdir()
        if os.name == "nt":
            (bin_ / "taskrail.cmd").write_text(f'@"{sys.executable}" -m taskrail.cli %*\n', encoding="utf-8")
            path = [str(bin_), str(Path(sys.executable).parent)]
            shells = {"cmd": lambda c: f'cmd /d /s /c "{c}"', "powershell": lambda c: ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", c]}
        else:
            for name, args in (("python", ""), ("taskrail", " -m taskrail.cli")):
                (bin_ / name).write_text(f'#!/bin/sh\nexec "{sys.executable}"{args} "$@"\n', encoding="utf-8"); (bin_ / name).chmod(0o755)
            path = [str(bin_)]
            shells = {s: (lambda c, s=s: [s, "-c", c]) for s in ("sh", "bash", "zsh") if shutil.which(s)}
        env = {**self.env, "PATH": os.pathsep.join([*path, os.environ["PATH"]])}
        for shell, argv in shells.items():
            cwd = self.d / shell; cwd.mkdir()
            for command, expected in steps:
                if shell == "powershell":  # from a file, so that no other program reads the line first
                    file = self.d.parent / "line.ps1"; file.write_text(command + "\nexit $LASTEXITCODE\n", encoding="utf-8")
                r = subprocess.run(argv(str(file) if shell == "powershell" else command), cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", **HIDE)
                out = r.stdout + r.stderr
                self.assertEqual(r.returncode, 1 if any(e.startswith("Blocked") for e in expected) else 0, f"{shell}: {command}\n{out}")
                for line in expected:
                    self.assertRegex(out, "(?m)^" + ".*".join(re.escape(p) for p in line.split("...")), f"{shell}: {command}")


if __name__ == "__main__":
    unittest.main()
