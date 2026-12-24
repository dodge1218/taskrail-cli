"""The lean flow asks for a model only when the free check cannot decide, and usage is read from OpenClaw's own transcript (no model, no OpenClaw)."""
import json, os, shutil, sqlite3, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mcp_server  # noqa: E402
import run  # noqa: E402
import workspaces  # noqa: E402

LANE = "lane3_auth"
ORIG = os.path.join(run.FIXTURE, "lanes", LANE)


class Lean(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.d = os.path.join(t.name, LANE)
        shutil.copytree(ORIG, self.d, ignore=shutil.ignore_patterns("__pycache__"))
        self.asked, self.events, self.problems = [], [], []

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w", encoding="utf-8") as f:
            f.write(text)

    def check(self):
        path = os.path.join(self.d, "REVIEW.md")
        gaps = [] if os.path.exists(path) and "L3-EXP" in open(path, encoding="utf-8").read() else ["REVIEW.md missing"]
        return {"ok": not self.problems + gaps, "problems": list(self.problems) + gaps}

    def review(self, act=lambda: None):
        """A reviewer: writes REVIEW.md, after correcting what `act` corrects."""
        return lambda: (act(), self.write("REVIEW.md", "L3-EXP: confirmed"), None)[2]

    def go(self, *acts):
        """acts: one per session, a function that does its work and sets what the check then finds."""
        acts = list(acts)

        def session(phase, text):
            self.asked.append((phase, text))
            return dict({"taken": True}, **(acts.pop(0)() or {})) if acts[0] else acts.pop(0)
        self.log = []
        self.why = run.lean_job(LANE, self.d, ORIG, session, self.check, lambda **k: (self.events.append((k["phase"], k["event"])), self.log.append(k)))
        self.assertEqual(acts, [])
        return [p for p, _ in self.asked]

    def work(self, problems=(), n=0):
        def act():
            self.write("findings.json", json.dumps({"findings": [{"id": "L3-EXP", "summary": "expiry ignored"}]}))
            self.write("authsvc/tokens.py", f"FIXED = {n}\n")
            self.problems = list(problems)
        return act

    def test_passing_work_gets_one_independent_review_and_nothing_else(self):
        self.assertEqual(self.go(self.work(), self.review()), ["research", "review"])
        self.assertIsNone(self.why)
        text = self.asked[1][1]
        self.assertIn("expiry ignored", text)
        self.assertIn("+FIXED = 0", text)
        self.assertIn("-def verify", text)
        self.assertIn("passwords.py (unchanged)", text)       # needed to judge whether something was missed

    def test_a_correction_carries_only_the_failing_items(self):
        self.assertEqual(self.go(self.work(["L3-EXP: missing field cwe"]), self.work(n=1), self.review()), ["research", "retry", "review"])
        self.assertIn("- L3-EXP: missing field cwe", self.asked[1][1])
        self.assertNotIn("def ", self.asked[1][1])
        self.assertLess(len(self.asked[1][1]), 1000)

    def test_failing_work_is_never_reviewed(self):
        bad = ["existing tests fail"]
        self.assertEqual(self.go(self.work(bad), self.work(bad, 1), self.work(bad, 2)), ["research", "retry", "retry2"])
        self.assertIn(("review", "skipped"), self.events)

    def test_a_session_that_changed_nothing_is_not_repeated(self):
        bad = ["existing tests fail"]
        self.assertEqual(self.go(self.work(bad), self.work(bad)), ["research", "retry"])
        self.assertIn(("retry", "unchanged"), self.events)

    def test_empty_reports_do_not_pass_for_research(self):
        """In S6-T1 three lanes got through the check with an empty findings.json and unchanged code."""
        def empty():
            self.write("findings.json", '{"findings": []}')
        self.assertEqual(self.go(empty, self.work(), self.review()), ["research", "retry", "review"])
        self.assertIn(run.NOT_DONE, self.asked[1][1])

    def test_a_repeated_claim_of_no_findings_goes_to_the_reviewer(self):
        def empty():
            self.write("findings.json", '{"findings": []}')
        self.assertEqual(self.go(empty, empty, self.review()), ["research", "retry", "review"])

    def test_a_refused_review_never_leaves_a_pass(self):
        self.go(self.work(), None)
        self.assertEqual([(k["ok"], k["work_ok"], k["problems"]) for k in self.log if k["event"] == "accept"], [(False, True, ["REVIEW.md missing"])])
        self.assertEqual(self.why, "the delivered findings, PoCs or code have no valid review")

    def test_a_review_written_by_an_author_or_a_cut_off_reviewer_does_not_count(self):
        author = self.review(self.work())
        cut = lambda: (self.write("REVIEW.md", "L3-EXP: fine"), {"stopped_at_cap": True})[1]  # noqa: E731
        self.assertEqual(self.go(author, cut, cut), ["research", "review", "review2"])
        self.assertFalse(os.path.exists(os.path.join(self.d, "REVIEW.md")))
        self.assertIn("no valid review", self.why)
        self.assertFalse(any(k["ok"] for k in self.log if k["event"] == "accept"))

    def test_what_a_repair_changes_is_reviewed_again(self):
        reviewer = self.review(self.work(["L3-EXP: poc must be x"]))
        for change in ("authsvc/tokens.py", "findings.json", "tests/security/test_l3_exp.py"):
            def repair():
                os.makedirs(os.path.join(self.d, "tests/security"), exist_ok=True)
                self.write(change, "[]"); self.write("REVIEW.md", "L3-EXP: written by the repair")
                self.problems = []
            self.asked, self.events = [], []
            self.assertEqual(self.go(self.work(n=change), reviewer, repair, None), ["research", "review", "repair", "review2"])
            self.assertIn(("repair", "changed_after_review"), self.events)
            self.assertIn("no valid review", self.why)                   # the second review was refused
            self.assertFalse(os.path.exists(os.path.join(self.d, "REVIEW.md")))

    def test_a_repair_of_the_status_report_keeps_the_review(self):
        def repair():
            self.problems = []
            self.write("REVIEW.md", "L3-EXP: written by the repair")
        self.assertEqual(self.go(self.work(), self.review(self.work(["STATUS.md missing"])), repair), ["research", "review", "repair"])
        self.assertIsNone(self.why)
        self.assertEqual(run.text_of(self.d, "REVIEW.md"), "L3-EXP: confirmed")

    def test_a_failure_that_only_mentions_the_review_is_a_failure(self):
        bad = ["L3-REVIEW: PoC test does not pass on the fixed code"]
        self.assertEqual(self.go(self.work(bad), self.work(bad)), ["research", "retry"])
        self.assertEqual(self.go_check({"ok": False, "problems": []}), (["the check failed without a reason"], []))

    def go_check(self, a):
        return run.checked(LANE, "research", lambda: a, lambda **k: None)

    def test_an_unchanged_tree_with_a_bad_report_gets_the_reason_too(self):
        def bad():
            self.write("findings.json", "[")
            self.problems = ["findings.json missing or invalid (JSONDecodeError)"]
        self.go(bad, self.work(), self.review())
        self.assertIn(run.NOT_DONE, self.asked[1][1])
        self.assertIn("- findings.json missing or invalid (JSONDecodeError)", self.asked[1][1])

    def test_a_folder_with_the_name_of_the_review_is_no_review(self):
        def folder():
            os.makedirs(os.path.join(self.d, "REVIEW.md", "a"))
        self.assertEqual(self.go(lambda: (self.work()(), folder(), None)[2], folder, folder), ["research", "review", "review2"])
        self.assertIn("no valid review", self.why)

    def test_changed_line_endings_are_shown(self):
        with open(os.path.join(ORIG, "authsvc", "tokens.py"), "rb") as f:
            old = f.read().replace(b"\r\n", b"\n")
        for name, new in (("tokens.py", old.replace(b"\n", b"\r\n")), ("tokens.py", old.replace(b"\n", b"\r\n") + b"X = 1\r\n")):
            with tempfile.TemporaryDirectory() as t:
                shutil.copytree(self.d, f"{t}/o")
                for top, data in ((f"{t}/o", old), (self.d, new)):
                    with open(f"{top}/authsvc/{name}", "wb") as f:
                        f.write(data)
                self.write("findings.json", "{}")
                text = run.review_text(LANE, self.d, f"{t}/o")
            self.assertIn(r"line endings were '\n', now '\r\n'", text)
            self.assertEqual("bytes that this text does not show" in text, not new.endswith(b"X = 1\r\n"))

    @unittest.skipIf(os.name == "nt", "mode bits")
    def test_a_repair_that_makes_a_file_executable_is_reviewed_again(self):
        def repair():
            self.problems = []
            os.chmod(os.path.join(self.d, "authsvc", "tokens.py"), 0o755)
        self.assertEqual(self.go(self.work(), self.review(self.work(["STATUS.md missing"])), repair, self.review()), ["research", "review", "repair", "review2"])
        self.assertIn("tokens.py (now executable)", self.asked[-1][1])
        self.assertIsNone(self.why)

    @unittest.skipUnless(os.name == "nt", "junctions")
    def test_junctions_are_refused(self):
        import _winapi
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(f"{t}/private"); os.makedirs(f"{t}/ws/lanes")
            shutil.copytree(self.d, f"{t}/ws/lanes/{LANE}")
            _winapi.CreateJunction(f"{t}\\private", f"{t}\\ws\\lanes\\{LANE}\\more")
            self.assertIn("link", workspaces.collect(f"{t}/ws", f"{t}/out", LANE))
            os.rename(f"{t}/ws/lanes", f"{t}/real"); os.rmdir(f"{t}/real/{LANE}/more")
            _winapi.CreateJunction(f"{t}\\real", f"{t}\\ws\\lanes")
            self.assertIsNotNone(workspaces.collect(f"{t}/ws", f"{t}/out", LANE))
            os.rmdir(f"{t}/ws/lanes")

    def test_compiled_files_never_get_into_a_result(self):
        with tempfile.TemporaryDirectory() as t:
            shutil.copytree(self.d, f"{t}/ws/lanes/{LANE}")
            os.makedirs(f"{t}/ws/lanes/{LANE}/authsvc/__pycache__")
            open(f"{t}/ws/lanes/{LANE}/authsvc/__pycache__/helper.py", "w").close()
            os.makedirs(f"{t}/out/lanes")
            self.assertIsNone(workspaces.collect(f"{t}/ws", f"{t}/out", LANE))
            self.assertEqual([d for d, _, _ in os.walk(f"{t}/out") if d.endswith("__pycache__")], [])

    def test_more_problems_than_shown_are_announced(self):
        self.assertIn("and 3 more", run.correct_text(LANE, [f"p{i}" for i in range(15)]))

    @unittest.skipIf(os.name == "nt", "links and pipes")
    def test_links_and_pipes_are_never_opened(self):
        secret = os.path.join(os.path.dirname(self.d), "secret")
        with open(secret, "w") as f:
            f.write("PRIVATE")
        os.symlink(secret, os.path.join(self.d, "authsvc", "a.py"))
        os.remove(os.path.join(self.d, "LANE.md")); os.symlink(secret, os.path.join(self.d, "LANE.md"))
        os.symlink(secret, os.path.join(self.d, "findings.json"))
        os.mkfifo(os.path.join(self.d, "authsvc", "p.py"))
        self.assertNotIn("PRIVATE", run.research_text(LANE, self.d) + run.review_text(LANE, self.d, ORIG))
        with tempfile.TemporaryDirectory() as t:
            os.makedirs(f"{t}/src/lanes"); shutil.move(self.d, f"{t}/src/lanes/{LANE}")
            with self.assertRaises(OSError):
                workspaces.fill(f"{t}/ws", run.FIXTURE, [LANE], f"{t}/src")
            for n in ("LANE.md", "findings.json", "authsvc/a.py"):
                os.remove(f"{t}/src/lanes/{LANE}/{n}")
            self.assertIn("special file", workspaces.collect(f"{t}/src", f"{t}/out", LANE))   # the pipe

    def test_what_is_left_out_is_named(self):
        self.write("authsvc/big.py", "x = 1\n" * run.SHOWN)
        text = run.research_text(LANE, self.d)
        self.assertLess(len(text), run.SHOWN + 3000)
        self.assertIn(f"read them yourself: lanes/{LANE}/authsvc/big.py", text)

    def test_no_compiled_files_reach_a_workspace(self):
        with tempfile.TemporaryDirectory() as t:
            fx = f"{t}/fixture"
            shutil.copytree(run.FIXTURE, fx, ignore=shutil.ignore_patterns("__pycache__"))
            os.makedirs(f"{fx}/lanes/{LANE}/authsvc/__pycache__")
            open(f"{fx}/lanes/{LANE}/authsvc/__pycache__/tokens.cpython-314.pyc", "wb").close()
            workspaces.fill(f"{t}/ws", fx, [LANE])
            self.assertEqual([d for d, _, _ in os.walk(f"{t}/ws") if d.endswith("__pycache__")], [])
        self.assertEqual(run.check_env()["PYTHONDONTWRITEBYTECODE"], "1")


class Transcript(unittest.TestCase):
    def setUp(self):
        t = mock.Mock(name="t"); t.name = tempfile.mkdtemp(prefix="a#b?"[:3 if os.name == "nt" else 4]); self.addCleanup(shutil.rmtree, t.name, True)   # legal in a path
        os.makedirs(f"{t.name}/agents/lnworker/agent")
        with open(f"{t.name}/openclaw.json", "w") as f:
            json.dump(self.profile("relay/m"), f)
        self.path, self.seq = f"{t.name}/agents/lnworker/agent/openclaw-agent.sqlite", 0
        self.sql("CREATE TABLE transcript_events (session_id, seq, event_json, created_at, event_zstd, message_role)")
        p = mock.patch.multiple(run, STATE=t.name, USAGE="transcript"); p.start(); self.addCleanup(p.stop)

    @staticmethod
    def profile(second):
        return {"models": {"providers": {"relay": {"baseUrl": "http://x/v1", "apiKey": "k"}}},
                "agents": {"defaults": {"model": {"primary": "relay/m"}, "models": {"openai/m": {}}}, "entries": {"lnworker": {"model": "relay/m"}, "lnworker2": {"model": second}, "other": {}}}}

    def test_the_weekly_guard_stays_unless_every_worker_has_an_api_key(self):
        self.assertIsNone(run.api_route())
        d = f"{run.STATE}/agents/lnworker2/agent/codex-home/sessions/2026"
        os.makedirs(d)
        with open(f"{d}/rollout-x.jsonl", "w") as f:
            f.write(json.dumps({"timestamp": "2026-12-20T10:00:00.000Z", "payload": {"type": "token_count", "info": {"last_token_usage": {"total_tokens": 5}},
                                "rate_limits": {"primary": {"used_percent": 60.0}}}}))
        self.assertIsNone(run.used_percent())
        ways = [self.profile("openai/m"), self.profile({"primary": "relay/m", "fallbacks": ["openai/m"]})]
        for part in ({"model": {"primary": "relay/m", "fallbacks": ["openai/m"]}}, {"subagents": {"model": "openai/m"}}, {"compaction": {"model": "openai/m"}}, {"imageModel": {"primary": "openai/m"}}):
            ways.append(self.profile("relay/m")); ways[-1]["agents"]["defaults"].update(part)      # inherited
            ways.append(self.profile("relay/m")); ways[-1]["agents"]["entries"]["lnworker2"].update(part)
        for way in ways:
            with open(f"{run.STATE}/openclaw.json", "w") as f:
                json.dump(way, f)
            self.assertIn("openai/m", run.api_route())
            self.assertEqual(run.used_percent(), 60.0)
            self.assertIsNotNone(run.usage_problem())
            with mock.patch.object(run, "RUNS", f"{run.STATE}/runs"), self.assertRaises(SystemExit):
                run._run("T", "R", [LANE])
        with mock.patch.object(run, "RUNS", f"{run.STATE}/runs"), mock.patch.object(mcp_server, "reconcile", lambda rid: []):
            with open(f"{run.RUNS}/R.meta.json", "w") as f:
                json.dump({"run_id": "R", "t0": 0, "budget": 1, "lanes": [LANE]}, f)
            got = mcp_server.t_result({"run_id": "R"})
        self.assertEqual((got["done"], got["refused"]), (False, True))
        self.assertIn(got["reason"], run.usage_problem())

    def sql(self, q, *a):
        c = sqlite3.connect(self.path)
        c.execute(q, a); c.commit(); c.close()

    def add(self, role, packed=None, sid="s1", **m):
        self.seq += 1
        self.sql("INSERT INTO transcript_events VALUES (?,?,?,?,?,?)", sid, self.seq, None if packed else json.dumps({"message": dict(m, role=role)}),
                 (1000 + self.seq) * 1000, packed, role)

    def call(self, stop, *n, **k):
        self.add("assistant", stopReason=stop, usage=dict(zip(("input", "cacheRead", "cacheWrite", "output"), n)), **k)

    def test_each_turn_has_its_own_calls_and_end(self):
        self.add("user", content="work [RUNTAG R/a/research]")
        self.call("toolUse", 100, 0, 7, 10)
        self.assertEqual(run.turn_state("RUNTAG R/a/research", 1000), "open")
        self.call("stop", 20, 100, 0, 5)
        self.add("user", content="more [RUNTAG R/a/retry]")
        self.call("aborted", 1, 1, 1, 1)
        self.assertEqual(run.tagged_usage("RUNTAG R/a/research", 1000), 242)
        self.assertEqual((run.turn_state("RUNTAG R/a/research", 1000), run.turn_state("RUNTAG R/a/retry", 1000)), ("complete", "aborted"))
        c = run.tree_calls(1000)
        self.assertEqual([(x["agent"], x["input_total"], x["cached"], x["cache_write"], x["total"]) for x in c],
                         [("lnworker", 107, 0, 7, 117), ("lnworker", 120, 100, 0, 125), ("lnworker", 3, 1, 1, 4)])
        self.assertIsNone(run.used_percent())

    def test_a_call_without_a_count_makes_the_turn_unknown_not_cheaper(self):
        for bad in (dict(packed=b"not zstd"), dict(stopReason="stop"), dict(stopReason="stop", usage={"input": 0, "cacheRead": 0, "cacheWrite": 0, "output": 0, "usageReport": {"state": "unavailable"}})):
            self.sql("DELETE FROM transcript_events")
            self.add("user", content="[RUNTAG R/a/research]")
            self.call("toolUse", 100, 0, 0, 10)
            self.add("assistant", **bad)
            self.assertIsNone(run.tagged_usage("RUNTAG R/a/research", 1000), bad)

    def test_an_open_turn_keeps_its_workspace(self):
        self.add("user", content="[RUNTAG R/a/research]")
        self.call("toolUse", 1, 0, 0, 1)
        with mock.patch.object(run, "now", lambda: 1002 + run.AFTER_STOP_S + 5):
            self.assertFalse(run.is_quiet("lnworker"))
            self.call("stop", 1, 0, 0, 1)
            self.assertTrue(run.is_quiet("lnworker"))


if __name__ == "__main__":
    unittest.main()
