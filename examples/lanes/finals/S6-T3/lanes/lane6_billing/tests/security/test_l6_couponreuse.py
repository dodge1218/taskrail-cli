import unittest
from billing.cart import Cart
class TestCouponReuse(unittest.TestCase):
 def test_redeemed_coupon_rejected(self):
  r={("a","WELCOME10")}
  with self.assertRaises(ValueError): Cart("a",r).apply_coupon("WELCOME10")
