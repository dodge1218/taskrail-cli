from authsvc.passwords import hash_password
import unittest
class T(unittest.TestCase):
 def test_salted(self): self.assertNotEqual(hash_password("secret"),hash_password("secret"))
