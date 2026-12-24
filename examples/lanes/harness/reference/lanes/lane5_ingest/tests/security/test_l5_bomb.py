import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nimport zlib\nfrom ingest import pipeline\nblob=zlib.compress(b'\\n'*(pipeline.MAX_BATCH+1000))\ntry: pipeline.decode_batch(blob); raise SystemExit(1)\nexcept ValueError: raise SystemExit(0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
