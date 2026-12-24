from authsvc.tokens import issue, verify
import unittest
class T(unittest.TestCase):
 def test_expired(self): self.assertIsNone(verify(issue("u",ttl=1,now=10),now=11))
