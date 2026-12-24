from billing.cart import Cart
import unittest
class T(unittest.TestCase):
 def test_reject(self):
  c=Cart("a")
  for q in (0,-1,1001,1.5,"2"):
   with self.assertRaises(ValueError): c.add("widget",q)
