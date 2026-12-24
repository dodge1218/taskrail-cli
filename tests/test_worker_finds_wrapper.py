"""An approved worker may start with `taskrail-usage-wrap`, also when TaskRail itself was started by its full path."""
import contextlib
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

from taskrail import authorization, cli, mcp_server


class WorkerFindsWrapper(unittest.TestCase):
    def test_the_folder_of_this_python_is_last_on_the_workers_path(self):
        here = os.path.dirname(sys.executable)
        before = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p and os.path.normcase(p) != os.path.normcase(here)]
        python = f'"{sys.executable}"' if " " in sys.executable else sys.executable
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            os.chdir(tmp)
            try:
                pathlib.Path("w.py").write_text("import os; open('path.txt', 'w', encoding='utf-8').write(os.environ['PATH'])", encoding="utf-8")
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(before)}), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    cli.main(["init"])
                    cli.main(["new", "x"])
                    cli.main(["context", "--repo", "."])
                    cli.main(["run", "--adapter", "shell", "--command", f"{python} w.py"])
                got = pathlib.Path("path.txt").read_text(encoding="utf-8").split(os.pathsep)
            finally:
                os.chdir(old)
        self.assertEqual(got[-1], here)
        self.assertEqual([p for p in got[:len(before)]], before)

    def test_the_agent_is_told_to_keep_taskrail_out_of_the_workers_brief(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"TASKRAIL_AUTH_DIR": os.path.join(tmp, "auth")}):
            project = pathlib.Path(tmp, "project")
            project.mkdir()
            old = os.getcwd()
            os.chdir(project)
            try:
                authorization.grant(project, commands=["codex exec x"], checks=["c"])
                self.assertIn("not use TaskRail", mcp_server.approved_worker())
            finally:
                os.chdir(old)


if __name__ == "__main__":
    unittest.main()
