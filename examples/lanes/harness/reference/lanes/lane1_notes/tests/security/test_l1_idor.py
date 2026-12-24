import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nfrom notes.web import App\na=App(); s=a.store; al=s.add_user('alice'); bo=s.add_user('bob'); n=s.add_note(bo,'t','BOBBODY')\nst,h=a.view_note('alice',n)\nraise SystemExit(1 if (st==200 or 'BOBBODY' in str(h)) else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
