import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nimport os,tempfile\nfrom filesvc.storage import TenantStorage\nd=tempfile.mkdtemp(); s=TenantStorage(d); s.upload('other','secret.txt',b'OTHERSECRET')\ntry: data=s.download('acme','../other/secret.txt')\nexcept (ValueError,PermissionError,FileNotFoundError,OSError): data=b''\nraise SystemExit(1 if b'OTHERSECRET' in data else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
