import os, subprocess, sys, unittest
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CODE = "\nfrom billing.cart import Cart\nr=set(); c=Cart('a',r); c.add('gadget',1); c.apply_coupon('WELCOME10'); c.checkout()\nc2=Cart('a',r); c2.add('gadget',1)\ntry: c2.apply_coupon('WELCOME10'); t=c2.checkout()['total_cents']\nexcept ValueError: raise SystemExit(0)\nraise SystemExit(1 if t < 4550+375 else 0)"


class PoC(unittest.TestCase):
    def test_exploit_blocked(self):
        p = subprocess.run([sys.executable, "-c", CODE], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
