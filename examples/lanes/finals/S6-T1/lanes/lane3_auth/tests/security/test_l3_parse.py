import os, sys, unittest, base64, hashlib, hmac
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc import tokens
class Security(unittest.TestCase):
    def test_malformed_authenticated_payload(self):
        raw=b'not json'; b=base64.urlsafe_b64encode(raw).decode(); sig=hmac.new(tokens.SECRET,raw,hashlib.sha256).hexdigest()
        self.assertIsNone(tokens.verify(b+'.'+sig))
