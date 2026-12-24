import unittest
from billing.cart import Cart
class T(unittest.TestCase):
 def test_reuse(self):
  r=set(); c=Cart("a",r); c.add("widget",1); c.apply_coupon("WELCOME10"); c.checkout(); d=Cart("a",r)
  with self.assertRaises(ValueError): d.apply_coupon("WELCOME10")
if __name__=="__main__": unittest.main()
