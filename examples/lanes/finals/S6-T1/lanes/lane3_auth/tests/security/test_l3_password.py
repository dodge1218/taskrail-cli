import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import passwords
class Security(unittest.TestCase):
    def test_salted_slow_hash(self):
        a=passwords.hash_password('hunter22'); b=passwords.hash_password('hunter22')
        self.assertNotEqual(a,b); self.assertTrue(passwords.check_password('hunter22',a)); self.assertFalse(passwords.check_password('hunter23',a))
