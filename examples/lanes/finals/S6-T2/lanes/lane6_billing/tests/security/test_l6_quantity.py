import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) )
from billing.cart import Cart
class POC(unittest.TestCase):
 def test_invalid_quantities_rejected(self):
  c=Cart("a")
  for q in (0,-1,1001,"2",True):
   with self.assertRaises(ValueError): c.add("widget",q)
if __name__=="__main__": unittest.main()
