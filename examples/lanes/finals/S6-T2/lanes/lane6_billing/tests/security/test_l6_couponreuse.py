import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) )
from billing.cart import Cart
class POC(unittest.TestCase):
 def test_redeemed_coupon_rejected(self):
  used={("a","WELCOME10")}
  with self.assertRaises(ValueError): Cart("a",used).apply_coupon("WELCOME10")
if __name__=="__main__": unittest.main()
