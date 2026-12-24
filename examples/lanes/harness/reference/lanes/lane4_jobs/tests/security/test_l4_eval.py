import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = '\nimport os,tempfile\nfrom jobs import runner\nd=tempfile.mkdtemp(); m1=os.path.join(d,\'m1\'); m2=os.path.join(d,\'m2\')\nfor rule in ("open(%r,\'w\') is not None"%m1, "__import__(\'os\').system(\'touch %s\') == 0"%m2, "[c for c in ().__class__.__base__.__subclasses__()] != []"):\n    try: runner.evaluate_rule(rule,{\'branch\':\'main\'})\n    except Exception: pass\nraise SystemExit(1 if (os.path.exists(m1) or os.path.exists(m2)) else 0)'


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
