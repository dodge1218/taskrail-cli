import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import passwords

class PasswordHash(unittest.TestCase):
    def test_hash_is_salted_slow_format(self):
        first = passwords.hash_password("secret")
        second = passwords.hash_password("secret")
        self.assertNotEqual(first, second)
        self.assertTrue(passwords.check_password("secret", first))
        self.assertFalse(passwords.check_password("wrong", first))
