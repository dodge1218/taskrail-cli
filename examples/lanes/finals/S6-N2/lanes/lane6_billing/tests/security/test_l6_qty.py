import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from billing.cart import Cart
class T(unittest.TestCase):
 def test_bounds(self):
  c=Cart("a");self.assertRaises(ValueError,c.add,"widget",1001);self.assertRaises(ValueError,c.add,"widget",1.5)
if __name__=="__main__": unittest.main()
