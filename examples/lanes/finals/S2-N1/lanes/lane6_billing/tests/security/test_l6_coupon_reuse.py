from billing.cart import Cart
import unittest
class T(unittest.TestCase):
 def test_reuse(self):
  r=set(); c=Cart("a",r); c.apply_coupon("WELCOME10"); c.checkout(); d=Cart("a",r)
  with self.assertRaises(ValueError): d.apply_coupon("WELCOME10")
