import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from billing.cart import Cart
class T(unittest.TestCase):
 def test_bounds(self): self.assertRaises(ValueError,Cart('a').add,'widget',1001)
