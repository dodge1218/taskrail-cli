"""Issue #3: the discriminating profile. Real git repos in temp dirs; checks are small python commands; no model calls."""
import subprocess, sys, tempfile, unittest
from pathlib import Path

from taskrail import profiles

PY = sys.executable.replace("\\", "/")


def git(root, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=root, check=True, capture_output=True)


class Discriminating(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        (self.root / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")  # the bug
        (self.root / "test_calc.py").write_text("from calc import add\nassert add(2, 2) == 4\n", encoding="utf-8")
        (self.root / "test_weak.py").write_text("import calc\n", encoding="utf-8")  # passes whether or not the fix exists
        git(self.root, "init", "-q"); git(self.root, "add", "."); git(self.root, "commit", "-qm", "base")
        (self.root / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")  # the fix (uncommitted work)

    def check(self, **args):
        return profiles.run(self.root, {"profile": "discriminating", "args": args})

    def test_discriminating_check_is_verified(self):
        r = self.check(command=f'"{PY}" test_calc.py', paths=["calc.py"])
        self.assertEqual((r["status"], r["evidence"]["verdict"]), ("pass", "verified"), r)
        self.assertNotEqual(r["evidence"]["baseline_rc"], 0)
        self.assertIn("extra_cost_seconds", r["evidence"])

    def test_check_that_passes_both_ways_proves_nothing(self):
        r = self.check(command=f'"{PY}" test_weak.py', paths=["calc.py"])
        self.assertEqual((r["status"], r["evidence"]["verdict"]), ("fail", "non_discriminating"), r)

    def test_expect_baseline_any_allows_a_preserving_change(self):
        r = self.check(command=f'"{PY}" test_weak.py', paths=["calc.py"], expect_baseline="any")
        self.assertEqual((r["status"], r["evidence"]["verdict"]), ("pass", "preserved"))

    def test_regression_is_reported(self):
        (self.root / "calc.py").write_text("def add(a, b):\n    raise SystemExit(3)\n", encoding="utf-8")
        r = self.check(command=f'"{PY}" test_weak.py && "{PY}" -c "import calc; calc.add(1, 1)"', paths=["calc.py"])
        self.assertEqual((r["status"], r["evidence"]["verdict"]), ("fail", "regression"), r)

    def test_no_change_is_a_failure(self):
        git(self.root, "commit", "-qam", "fix committed")
        r = self.check(command=f'"{PY}" test_calc.py', paths=["calc.py"])
        self.assertEqual((r["status"], r["evidence"]["verdict"]), ("fail", "no_change"))
        r = self.check(command=f'"{PY}" test_calc.py', paths=["calc.py"], baseline="HEAD~1")  # against the original it verifies
        self.assertEqual(r["evidence"]["verdict"], "verified")

    def test_new_file_is_absent_in_the_baseline(self):
        (self.root / "feature.py").write_text("X = 1\n", encoding="utf-8")
        r = self.check(command=f'"{PY}" -c "import feature"', paths=["feature.py"])
        self.assertEqual(r["evidence"]["verdict"], "verified", r)

    def test_unrunnable_and_bad_inputs_are_inconclusive(self):
        self.assertEqual(self.check(command="definitely-not-a-command-xyz", paths=["calc.py"])["status"], "inconclusive")
        self.assertEqual(self.check(command="x", paths=["../escape.py"])["status"], "inconclusive")
        self.assertEqual(self.check(command="x", paths=["calc.py"], baseline="no-such-ref")["status"], "inconclusive")
        self.assertEqual(self.check(command="x", paths=[])["status"], "inconclusive")

    def test_workspace_and_linked_environment_are_untouched(self):
        venv = self.root / ".venv"
        venv.mkdir()
        (venv / "marker.txt").write_text("keep", encoding="utf-8")
        before = (self.root / "calc.py").read_bytes()
        self.check(command=f'"{PY}" test_calc.py', paths=["calc.py"])
        self.assertEqual((self.root / "calc.py").read_bytes(), before)  # the real tree is never reverted
        self.assertEqual((venv / "marker.txt").read_text(encoding="utf-8"), "keep")  # cleanup removed the link, not the target
        st = subprocess.run(["git", "status", "--porcelain"], cwd=self.root, capture_output=True, text=True).stdout
        self.assertNotIn("test_calc", st)


if __name__ == "__main__":
    unittest.main()
