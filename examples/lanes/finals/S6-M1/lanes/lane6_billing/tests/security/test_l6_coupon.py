import unittest
from billing.cart import Cart

class Security(unittest.TestCase):
    def test_qty_validation(self):
        for q in (0, -1, 1001, 1.5, True, '2'):
            with self.subTest(q=q), self.assertRaises(ValueError): Cart('a').add('widget', q)
    def test_account_redemption(self):
        used=set(); c=Cart('a',used); c.add('widget',1); c.apply_coupon('WELCOME10'); c.checkout()
        d=Cart('a',used)
        with self.assertRaises(ValueError): d.apply_coupon('WELCOME10')
