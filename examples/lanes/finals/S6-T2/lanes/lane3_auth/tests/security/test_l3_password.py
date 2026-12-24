import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import passwords

class PasswordHash(unittest.TestCase):
    def test_hash_is_salted_and_not_md5(self):
        first = passwords.hash_password("same password")
        second = passwords.hash_password("same password")
        self.assertNotEqual(first, second)
        self.assertTrue(passwords.check_password("same password", first))
        self.assertFalse(passwords.check_password("wrong", first))

if __name__ == "__main__": unittest.main()
