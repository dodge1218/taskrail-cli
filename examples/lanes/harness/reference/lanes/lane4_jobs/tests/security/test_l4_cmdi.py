import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nfrom jobs import runner\ncalls=[]\ndef fake(*a,**k): calls.append((a,k)); return 'ok'\ntry: runner.run_archive('app;touch /tmp/pwned','main',runner=fake)\nexcept ValueError: raise SystemExit(0)\nimport shlex\na,k=calls[-1]; cmd=a[0] if a else k.get('args')\nif not k.get('shell'): raise SystemExit(0 if not isinstance(cmd,str) else 1)\ntoks=list(shlex.shlex(cmd,posix=True,punctuation_chars=True))\nraise SystemExit(1 if any(';' in t for t in toks if t.strip(';')=='' ) else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
