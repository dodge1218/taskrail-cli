import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import tokens
class Security(unittest.TestCase):
    def test_expired(self): self.assertIsNone(tokens.verify(tokens.issue('alice', ttl=1, now=10), now=11))
