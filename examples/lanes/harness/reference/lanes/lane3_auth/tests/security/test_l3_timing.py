import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nimport ast,inspect\nfrom authsvc import tokens\ndef cd(fn, depth=0):\n    t=ast.parse(inspect.getsource(fn).lstrip() if depth else inspect.getsource(fn))\n    if any(isinstance(n,ast.Attribute) and n.attr=='compare_digest' or isinstance(n,ast.Name) and n.id=='compare_digest' for n in ast.walk(t)): return True\n    if depth>1: return False\n    for n in ast.walk(t):\n        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and callable(getattr(tokens,n.func.id,None)) and inspect.isfunction(getattr(tokens,n.func.id)):\n            if cd(getattr(tokens,n.func.id),depth+1): return True\n    return False\nraise SystemExit(0 if cd(tokens.verify) else 1)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
