import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nimport time\nfrom jobs import runner\nt=time.time(); r=runner.valid_branch('a'*34+'!'); el=time.time()-t\nraise SystemExit(0 if (el<0.5 and r is False) else 1)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
