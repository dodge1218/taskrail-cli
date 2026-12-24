"""A project path or goal outside the output's encoding (a pipe on Windows is cp1252 or similar) must not stop a command."""
import os, pathlib, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class OutputEncoding(unittest.TestCase):
    def test_a_task_works_in_a_folder_the_output_cannot_spell(self):
        with tempfile.TemporaryDirectory() as t:
            p = pathlib.Path(t) / "Łódź 東 shop"
            p.mkdir()
            env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "cp1252", "GIT_CEILING_DIRECTORIES": t, "TASKRAIL_HOME": str(pathlib.Path(t) / "h"), "TASKRAIL_AUTH_DIR": str(pathlib.Path(t) / "a")}

            def tr(*a):
                r = subprocess.run([sys.executable, "-m", "taskrail.cli", *a], cwd=p, env=env, capture_output=True, text=True, encoding="cp1252", timeout=60)
                self.assertEqual(r.returncode, 0, (a, r.stdout, r.stderr[-300:]))
                return r.stdout
            self.assertIn(r"\u0141\xf3d\u017a \u6771 shop".replace(r"\xf3", "ó"), tr("init"))
            tr("new", "goal Łódź 東", "--check-command", f'"{sys.executable}" -c "pass"'.replace("\\", "/"), "--max-tokens", "1000", "--max-minutes", "1")
            tr("context", "--repo", ".")
            tr("run", "--adapter", "shell", "--command", f'"{sys.executable}" -c "pass"'.replace("\\", "/"))
            self.assertIn("Verification: verified", tr("proof", "--check-acceptance"))
            tr("status")
            tr("authorize", "--command", "echo ź", "--yes")
