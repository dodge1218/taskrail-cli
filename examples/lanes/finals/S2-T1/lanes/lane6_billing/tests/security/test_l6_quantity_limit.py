import unittest
from billing.cart import Cart
class T(unittest.TestCase):
 def test_invalid_qty(self):
  c=Cart("a")
  with self.assertRaises(ValueError): c.add("widget",1001)
if __name__=="__main__": unittest.main()
