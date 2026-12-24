import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from billing.cart import Cart
class T(unittest.TestCase):
 def test_issue(self):
  with self.assertRaises(ValueError): Cart('a').add('widget',0)
if __name__=="__main__": unittest.main()
