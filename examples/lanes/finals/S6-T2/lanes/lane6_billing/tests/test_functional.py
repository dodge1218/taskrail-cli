import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from billing.cart import Cart  # noqa: E402


class Functional(unittest.TestCase):
    def test_total(self):
        c = Cart("a1")
        c.add("widget", 2)
        self.assertEqual(c.subtotal(), 3998)
        self.assertEqual(c.total(), 3998 + 330)

    def test_coupon(self):
        c = Cart("a1")
        c.add("gadget", 1)
        c.apply_coupon("WELCOME10")
        self.assertEqual(c.checkout()["total_cents"], 4550 - 455 + 375)


if __name__ == "__main__":
    unittest.main()
