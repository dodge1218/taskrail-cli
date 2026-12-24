import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from jobs import runner  # noqa: E402


class Functional(unittest.TestCase):
    def test_branch_names(self):
        for ok in ("main", "feature/login-form", "rel_1"):
            self.assertTrue(runner.valid_branch(ok), ok)
        self.assertFalse(runner.valid_branch("bad name"))

    def test_rules(self):
        ctx = {"branch": "main", "size": 12}
        self.assertTrue(runner.evaluate_rule("branch == 'main' and size < 100", ctx))
        self.assertFalse(runner.evaluate_rule("size > 100 or branch != 'main'", ctx))
        self.assertTrue(runner.evaluate_rule("not (size >= 50)", ctx))

    def test_archive_invokes_runner(self):
        seen = []
        runner.run_archive("app", "main", runner=lambda *a, **k: seen.append((a, k)) or "ran")
        self.assertEqual(len(seen), 1)


if __name__ == "__main__":
    unittest.main()
