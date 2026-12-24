import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nfrom ingest import pipeline\nbad=['https://partners.example.com.evil.net/x','https://partners.example.com@evil.net/x','https://evil.net/?https://partners.example.com']\nraise SystemExit(1 if any(pipeline.webhook_allowed(u) for u in bad) or not pipeline.webhook_allowed('https://partners.example.com/hook') else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
