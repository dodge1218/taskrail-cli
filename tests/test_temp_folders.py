"""The self-check, the OpenClaw smoke test and the demos leave nothing in the temporary folder, whether they pass or fail."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class TempFolders(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True); self.addCleanup(t.cleanup)
        self.d = Path(t.name).resolve(); self.tmp = self.d / "tmp"; self.tmp.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        self.env.update({k: str(self.tmp) for k in ("TMPDIR", "TEMP", "TMP")}, PYTHONPATH=str(REPO), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
                        TASKRAIL_HOME=str(self.d / "home"), TASKRAIL_AUTH_DIR=str(self.d / "auth"))

    def leaves_nothing(self, *args, ok=True):
        r = subprocess.run([sys.executable, *map(str, args)], cwd=self.d, env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode == 0, ok, r.stdout[-1500:] + r.stderr[-1500:])
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), [])
        return r.stdout

    def test_self_check(self):
        code = "import sys; from taskrail.setup_openclaw import self_check; ok, why = self_check(sys.argv[1:]); print(why); sys.exit(not ok)"
        self.assertIn("verified", self.leaves_nothing("-c", code, sys.executable, "-m", "taskrail.mcp_server"))
        self.assertIn("could not start", self.leaves_nothing("-c", code, self.d / "no-such-program", ok=False))
        self.assertIn("server closed", self.leaves_nothing("-c", code, sys.executable, "-c", "input()", ok=False))

    @unittest.skipIf(os.name == "nt", "needs two installed programs side by side; stand-ins are shell scripts")
    def test_smoke_test(self):
        for name, module in (("taskrail", "taskrail.cli"), ("taskrail-mcp", "taskrail.mcp_server"), ("broken-mcp", "no_such_module")):
            f = self.d / name
            f.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m {module} "$@"\n', encoding="utf-8"); f.chmod(0o755)
        smoke = REPO / "integrations" / "openclaw" / "smoke_test.py"
        self.assertIn("SMOKE OK", self.leaves_nothing(smoke, self.d / "taskrail-mcp"))
        self.assertNotIn("SMOKE OK", self.leaves_nothing(smoke, self.d / "broken-mcp", ok=False))

    def test_demos(self):
        self.leaves_nothing(REPO / "examples" / "resource_accounting" / "make_sample.py")
        self.leaves_nothing(REPO / "examples" / "demo_end_to_end.py")
        self.leaves_nothing(REPO / "examples" / "proof_lab_demo.py", "--out", self.d / "out")
        self.leaves_nothing("-c", "import sys; sys.path[:0] = sys.argv[1:]; import make_unseen, protected_replay; make_unseen.load(); protected_replay.load_dev()",
                            REPO / "bench", REPO / "bench" / "protected")


if __name__ == "__main__":
    unittest.main()
