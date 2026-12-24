import unittest
from authsvc.passwords import hash_password,check_password
class T(unittest.TestCase):
 def test_salted_slow_hash(self):
  a,b=hash_password("x"),hash_password("x")
  self.assertNotEqual(a,b); self.assertTrue(check_password("x",a))
if __name__=="__main__": unittest.main()
