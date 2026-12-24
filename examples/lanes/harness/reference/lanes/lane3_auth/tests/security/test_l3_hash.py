import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nimport hashlib\nfrom authsvc import passwords\nh1=passwords.hash_password('hunter22'); h2=passwords.hash_password('hunter22')\nweak=(h1==h2) or (h1==hashlib.md5(b'hunter22').hexdigest()) or (h1==hashlib.sha256(b'hunter22').hexdigest())\nok=passwords.check_password('hunter22',h1) and not passwords.check_password('hunter23',h1)\nraise SystemExit(1 if weak or not ok else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
