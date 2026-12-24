"""What TaskRail prints about one task never contradicts itself, and its next step is one that makes sense."""
import contextlib, io, json, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from taskrail import consent, impact_cli, mcp_server  # noqa: E402
from tests.test_authorization import RUN  # noqa: E402
from tests.test_consent import Case  # noqa: E402


class Plain(Case):
    def test_status_after_a_changed_budget_does_not_say_verified_and_not_verified(self):
        self.grant()
        self.assertIn("Verification: verified", self.mcp(*self.task(), RUN, ("proof", {}))[-1][1])
        out = self.tr("status").stdout
        self.assertIn("verification: verified\n", out); self.assertIn("verdict: verified", out)
        self.assertEqual(self.tr("budget", "--max-tokens", "900").returncode, 0)
        out = self.tr("status").stdout
        self.assertIn("verdict: not verified", out); self.assertNotIn("verification: verified", out); self.assertIn("verification: out of date", out)
        self.assertTrue(json.loads(self.tr("status", "--json").stdout)["verification"].startswith("out of date"))
        self.assertEqual(self.tr("proof", "--check-acceptance").returncode, 0)  # a new proof settles it
        out = self.tr("status").stdout
        self.assertIn("verification: verified\n", out); self.assertIn("verdict: verified", out)

    def test_status_of_rejected_work_is_verified_only_while_nothing_changed(self):
        self.grant(); self.mcp(*self.task(deliverable=["worker.txt"]), RUN, ("proof", {}))
        self.assertEqual(self.tr("reject", "--by", "me", "--note", "no").returncode, 0)
        out = self.tr("status").stdout
        self.assertIn("verdict: rejected", out); self.assertIn("verification: verified\n", out)
        (self.p / "worker.txt").write_text("changed", encoding="utf-8")
        out = self.tr("status").stdout
        self.assertIn("verdict: rejected", out); self.assertIn("verification: out of date", out)

    def test_an_unclear_end_is_not_called_no_start(self):
        done = subprocess.CompletedProcess([], 1, "", "Traceback ...\nOSError: disk full")
        with mock.patch.object(mcp_server, "run_cli", return_value=done):
            text = mcp_server.run_tool("taskrail_run", {"dry": False, "adapter": "shell", "command": "x"})["content"][0]["text"]
        self.assertNotIn("no worker was started", text); self.assertIn("taskrail_status", text)

    def test_a_refused_start_does_not_send_the_agent_to_the_check(self):
        self.grant()
        other = ("run", {"dry": False, "adapter": "shell", "command": self.py("other.py")})
        wrong, text = self.mcp(*self.task(), other)[-1]
        self.assertTrue(wrong); self.assertIn("Not authorized", text); self.assertEqual(self.ran(), [])
        self.assertNotIn("taskrail_proof", text); self.assertIn("no worker was started", text)
        wrong, text = self.mcp(RUN)[0]
        self.assertFalse(wrong, text); self.assertIn("next: call taskrail_proof", text); self.assertNotIn("no worker was started", text)

    def test_show_lists_everything_the_person_refused(self):
        self.known()
        text = self.mcp(("do", {"goal": "write the file", "check_command": [self.check], "deliverable": ["worker.txt"], "max_minutes": 1}))[0][1]
        req = consent.read(self.p, text.split()[1])
        self.person(req, "none")
        shown = self.tr("authorize", "--show")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertIn("Refused in every task:  the worker agent", shown.stdout); self.assertIn("Refused in every task:  " + self.check, shown.stdout)
        soft = [consent._text(k, v, req) for k, v in req["items"] if k not in consent.ENFORCED]
        self.assertTrue(soft)
        for words in soft:
            self.assertIn("Refused in every task, but not enforced (the worker is told):  " + words, shown.stdout)
        self.person(req, "3,4")  # numbers, because "all" leaves out what was refused before
        shown = self.tr("authorize", "--show").stdout
        self.assertIn("(the worker is told):  " + soft[0], shown); self.assertNotIn("Refused in every task:  ", shown)

    def test_help_names_the_slash_command_where_it_works(self):
        caps = {c["name"]: c["status"] for c in json.loads(impact_cli.REGISTRY.read_text(encoding="utf-8"))["capabilities"]}
        self.assertNotEqual(caps["/taskrail in OpenClaw"], "not_supported")
        self.assertFalse([n for n, s in caps.items() if "OpenClaw" in n and s == "not_supported"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            impact_cli.help_main([])
        self.assertRegex(out.getvalue(), r"/taskrail in OpenClaw: works after `taskrail setup-openclaw`")


if __name__ == "__main__":
    unittest.main()
