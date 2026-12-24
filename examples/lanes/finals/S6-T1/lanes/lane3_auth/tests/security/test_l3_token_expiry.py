import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import tokens
class Security(unittest.TestCase):
    def test_expired(self): self.assertIsNone(tokens.verify(tokens.issue('alice', ttl=1, now=10), now=11))
    def test_malformed_signed_payload(self):
        import base64, hashlib, hmac
        raw=b'not json'; b=base64.urlsafe_b64encode(raw).decode(); sig=hmac.new(tokens.SECRET,raw,hashlib.sha256).hexdigest()
        self.assertIsNone(tokens.verify(b+'.'+sig))
