"""A person tells an agent "keep it under $4": the limit reaches the task, the numbered request and the approved OpenClaw worker, and the agent cannot raise it."""
import json, os, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from taskrail import authorization, consent, mcp_server  # noqa: E402
from tests.test_authorization import RUN  # noqa: E402
from tests.test_consent import Case  # noqa: E402


class Dollars(Case):
    def setUp(self):
        super().setUp()
        home = self.d / "home"
        home.mkdir()
        (home / "router.json").write_text(json.dumps({"accounts": {}, "usd_per_1m": {"priced-1": {"in": 1.0, "out": 10.0}}}), encoding="utf-8")
        self.env["TASKRAIL_HOME"] = str(home)
        patch = mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(home)})
        patch.start(); self.addCleanup(patch.stop)

    def agent(self, model, out):
        """The fake OpenClaw agent reports this model and these output tokens when its turn ends ($10 for a million)."""
        doc = {"result": {"meta": {"agentMeta": {"model": model, "usage": {"input": 0, "output": out, "total": out}}}}}
        with open(self.d / "fake.py", "a", encoding="utf-8") as f:
            f.write(f"import json\nprint(json.dumps({doc!r}))\n")

    def test_the_request_shows_the_limit_and_when_it_is_checked(self):
        self.known()
        self.limited(4)
        for must in ("$4.00", "only when its turn ends", "may go over", "next start is refused", "no second start"):
            self.assertIn(must, self.text)
        self.assertNotIn("No dollar limit set", self.text)
        self.ask()
        self.assertIn("No dollar limit set.", self.text)

    def limited(self, usd, **kw):
        out = self.mcp(*self.task(deliverable=["worker.txt"], max_tokens=1000000, max_usd=usd), ("permission", kw))
        self.assertFalse(out[-1][0], out[-1])
        self.text = out[-1][1]
        return consent.read(self.p, self.text.split()[1])

    def test_a_model_without_a_price_is_said_before_the_yes(self):
        self.grant(worker=[str(self.prog), "agent", "--model", "x/no-price"], checks=[])
        authorization.grant(self.p, more={"known_worker": authorization.stored(self.p)[0]["worker"]})
        self.limited(4)
        self.assertIn("No price is known for model no-price", self.text)
        self.assertIn("usd_per_1m in router.json", self.text)

    def test_what_is_said_for_a_command(self):
        for command, must in (("python w.py", "CANNOT stop this program"), ("taskrail-router --task t.md", "before each model call if the router uses an API account. If it uses a CLI account"),
                              ("taskrail-usage-wrap --format claude -- claude --model priced-1 -p x", "after each model call"),
                              ("taskrail-usage-wrap --format claude -- claude -p x", "names no model")):
            self.known()
            self.limited(4, command=command)
            self.assertIn(must, self.text)

    def test_the_module_switch_of_python_is_no_model(self):
        wrap = f'"{sys.executable}" -m taskrail.usage_wrap --format claude '.replace("\\", "/")
        for command, names in ((wrap + "--model priced-1 -- claude -p x", None), (wrap + "-- claude -m no-price", "no-price"), (wrap + "-- python -X utf8 -m agent --model priced-1", None)):
            self.known()
            self.limited(4, command=command)
            self.assertNotIn("model taskrail", self.text)
            self.assertNotIn("model agent", self.text)
            (self.assertIn if names else self.assertNotIn)("No price is known", self.text)
            self.assertNotIn("names no model", self.text)

    def test_one_sentence_for_each_program_and_none_without_one(self):
        req = {"id": "0" * 16, "project": str(self.p), "task": "t", "goal": "g", "estimate": "", "days": None, "max_tokens": 10, "max_minutes": 1, "max_usd": 4}
        text = consent.render(self.p, {**req, "items": [["read", ""], ["command", "taskrail-router --task t.md"], ["command", "python3 agent.py"]]})
        self.assertRegex(text, r"Number 2: the limit is checked before each model call")
        self.assertRegex(text, r"Number 3: the limit CANNOT stop this program")
        text = consent.render(self.p, {**req, "items": [["read", ""], ["check", "true"]]})
        self.assertIn("$4.00", text)
        self.assertNotIn("CANNOT stop", text)

    def test_the_approved_agent_runs_until_the_limit_is_used_and_not_again(self):
        self.agent("priced-1", 500000)  # $5
        self.known()
        self.person(self.limited(4), "all")
        first, proof, again = self.mcp(RUN, ("proof", {}), RUN)
        self.assertEqual(len(self.ran()), 1, (first, again))
        self.assertIn("$5.00", first[1])
        self.assertIn("tells its cost only when its turn has ended", first[1])
        self.assertNotIn("cannot stop this worker", first[1])
        self.assertIn("OVER BUDGET", first[1])
        self.assertIn("Verification: verified", proof[1])
        self.assertIn("dollar budget exhausted", again[1])

    def test_an_unpriced_model_seen_after_the_turn_ends_the_starts(self):
        self.agent("no-price", 1000)
        self.known()
        self.person(self.limited(4), "all")
        first, again = self.mcp(RUN, RUN)
        self.assertEqual(len(self.ran()), 1, (first, again))
        self.assertIn("no price for what it used (no-price)", first[1])
        self.assertNotIn("$0", first[1])
        self.assertIn("dollar budget exhausted", again[1])
        self.assertIn("add the model to usd_per_1m", again[1])

    def test_an_agent_cannot_raise_the_limit(self):
        self.agent("priced-1", 1000)
        self.known()
        self.person(self.limited(4), "all for 30 days")
        self.assertIn("at most $4", "\n".join(authorization.show(self.p)))
        for limit in ({}, {"max_usd": 5}):
            r = self.mcp(*self.task(max_tokens=1000000, **limit), RUN)[-1]
            self.assertTrue(r[0], r)
            self.assertIn("dollar limit of at most $4", r[1])
        self.assertEqual(self.ran(), [])
        self.assertFalse(self.mcp(*self.task(max_tokens=1000000, max_usd=3), RUN)[-1][0])
        self.assertEqual([n for n, t in mcp_server.TOOLS.items() if "max_usd" in t["inputSchema"].get("properties", {})], ["taskrail_do", "taskrail_new"])
        with self.assertRaisesRegex(ValueError, "leave out: max_usd"):  # both only make a new task; an existing one keeps its limit
            mcp_server.do_task({"task_id": "task-1", "max_usd": 100})


if __name__ == "__main__":
    unittest.main()
