"""The lint step reads every Python file, also one with an unusual name or without an ending, and leaves only the recorded bench files out."""
import contextlib, importlib.util, io, tempfile, unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "lint.py"


@unittest.skipUnless(importlib.util.find_spec("pyflakes"), "pyflakes is not installed")
class Lint(unittest.TestCase):
    def test_every_python_file_is_read_and_a_problem_fails(self):
        spec = importlib.util.spec_from_file_location("lint", SCRIPT); lint = importlib.util.module_from_spec(spec); spec.loader.exec_module(lint)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            texts = {"taskrail/a b's.py": "import os\n", "scripts/tool": "#!/usr/bin/env python3\nimport os\n", "scripts/run": "#!/bin/sh\nimport os\n",
                     "bench/openclaw_arms/x.py": "import os\n", "bench/other/x.py": "import os\n"}
            for name, text in texts.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True); (root / name).write_text(text, encoding="utf-8")
            self.assertEqual({f.relative_to(root).as_posix() for f in lint.files(root)}, {"taskrail/a b's.py", "scripts/tool", "bench/other/x.py"})
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(lint.main(root), 1)
            self.assertIn("3 files checked, 3 problems", out.getvalue())
            for name in texts:
                (root / name).write_text("#!/usr/bin/env python3\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(lint.main(root), 0)


if __name__ == "__main__":
    unittest.main()
