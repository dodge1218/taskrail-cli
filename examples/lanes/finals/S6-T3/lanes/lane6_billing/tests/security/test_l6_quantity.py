import unittest
from billing.cart import Cart
class TestQuantity(unittest.TestCase):
 def test_rejects_invalid(self):
  c=Cart("a")
  for q in (0,-1,1001,1.5,"2"):
   with self.assertRaises(ValueError): c.add("widget",q)
