import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import tokens

class TokenExpiry(unittest.TestCase):
    def test_expired_token_rejected(self):
        self.assertIsNone(tokens.verify(tokens.issue("alice", ttl=1, now=100), now=101))

if __name__ == "__main__": unittest.main()
