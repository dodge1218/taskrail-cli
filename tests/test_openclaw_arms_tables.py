"""The published result tables rebuild from the published rows, without a model."""
import subprocess, sys, tempfile, unittest
from pathlib import Path

ARMS = Path(__file__).resolve().parents[1] / "bench" / "openclaw_arms"
TABLES = {"heldout_main_ABC": ("--split", "heldout", "--arms", "A,B,C", "--batch", "h10,y2,y3"),
          "heldout_models_ACDE": ("--split", "heldout", "--arms", "A,C,D,E", "--batch", "h10,y2,y3"),
          "tuning_board": ("--split", "tuning", "--batch", "t1,t2", "--skip", "lanes36")}


@unittest.skipUnless(ARMS.is_dir(), "the benchmark folder is not part of an installed package")
class Tables(unittest.TestCase):
    def test_tables_rebuild_from_the_published_rows(self):
        for name, options in TABLES.items():
            with self.subTest(table=name), tempfile.TemporaryDirectory() as t:
                md = Path(t) / "b.md"
                r = subprocess.run([sys.executable, str(ARMS / "report.py"), "board", str(ARMS / "results" / "runs.jsonl"), *options, "--md", str(md)], capture_output=True, text=True, encoding="utf-8", timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(md.read_text(encoding="utf-8"), (ARMS / "results" / f"{name}.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
