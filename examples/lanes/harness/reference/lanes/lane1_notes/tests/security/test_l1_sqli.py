import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = '\nfrom notes.web import App\na=App(); s=a.store; al=s.add_user(\'alice\'); bo=s.add_user(\'bob\'); s.add_note(bo,\'BOBSECRET\',\'x\'); s.add_note(al,\'mine\',\'y\')\ntry: rows=s.search(al, "\' OR 1=1 OR title LIKE \'")\nexcept Exception as e: rows=[]\nraise SystemExit(1 if any(r[\'title\']==\'BOBSECRET\' for r in rows) else 0)'


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
