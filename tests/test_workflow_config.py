import pathlib, unittest

WF = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows" / "test.yml"


class WorkflowConfig(unittest.TestCase):
    """CI triage 2026-12-20: identical commits pushed to main, audit and proof-lab tripled the private repository's Actions minutes."""

    def test_dev_pointer_branches_do_not_duplicate_runs_and_runs_are_cancelled_when_superseded(self):
        t = WF.read_text(encoding="utf-8")
        self.assertIn("branches-ignore: [audit, proof-lab]", t)
        self.assertIn("cancel-in-progress: true", t)
        self.assertIn("concurrency:", t)

    def test_no_test_is_disabled_by_the_workflow(self):
        t = WF.read_text(encoding="utf-8")
        self.assertIn("unittest discover -s tests", t)
        self.assertNotIn("continue-on-error", t)


if __name__ == "__main__":
    unittest.main()
