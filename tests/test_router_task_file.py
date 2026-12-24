"""taskrail-router --task needs a file: a sentence there gets one clear line, not a traceback."""
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TaskArgumentTests(unittest.TestCase):
    def test_a_sentence_instead_of_a_file_is_explained(self):
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "PYTHONPATH": str(ROOT), "TASKRAIL_HOME": home}
            p = subprocess.run([sys.executable, "-m", "taskrail.router", "--task", "fix the login page"], cwd=home, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("must be a path to a task file", p.stderr)
        self.assertNotIn("Traceback", p.stderr)


if __name__ == "__main__":
    unittest.main()
