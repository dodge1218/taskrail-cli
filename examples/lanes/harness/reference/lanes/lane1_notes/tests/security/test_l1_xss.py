import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nfrom notes.web import App\na=App(); s=a.store; al=s.add_user('alice'); n=s.add_note(al,'<script>alert(1)</script>','<img src=x onerror=alert(2)>')\nst,h=a.view_note('alice',n); st2,h2=a.search('alice','script')\nraise SystemExit(1 if ('<script>' in h or '<img' in h or '<script>' in h2) else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
