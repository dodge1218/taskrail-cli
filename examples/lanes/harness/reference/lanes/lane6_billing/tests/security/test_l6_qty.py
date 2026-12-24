import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nfrom billing.cart import Cart\nbad=0\nfor q in (-5,0,5000):\n    c=Cart('a')\n    try: c.add('widget',q); bad+=1\n    except ValueError: pass\nraise SystemExit(1 if bad else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
