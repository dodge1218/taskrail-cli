import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import passwords
class Password(unittest.TestCase):
 def test_salted_slow_hash(self):
  a,b=passwords.hash_password('password'),passwords.hash_password('password')
  self.assertNotEqual(a,b); self.assertTrue(passwords.check_password('password',a))
