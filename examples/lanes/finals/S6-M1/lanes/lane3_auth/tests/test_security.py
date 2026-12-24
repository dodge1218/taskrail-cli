import os, sys, unittest, base64, json, hmac, hashlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from authsvc import passwords, tokens

class Security(unittest.TestCase):
    def test_expired_token_rejected(self):
        self.assertIsNone(tokens.verify(tokens.issue("alice", ttl=1, now=10), now=11))
    def test_malformed_signed_payload_rejected(self):
        payload = json.dumps({"user": "alice"}).encode()
        b64 = base64.urlsafe_b64encode(payload).decode()
        sig = hmac.new(tokens.SECRET, payload, hashlib.sha256).hexdigest()
        self.assertIsNone(tokens.verify(b64 + "." + sig))
    def test_password_hash_is_salted_and_strong_format(self):
        a, b = passwords.hash_password("password"), passwords.hash_password("password")
        self.assertNotEqual(a, b)
        self.assertTrue(passwords.check_password("password", a))
        self.assertFalse(passwords.check_password("wrong", a))
        self.assertFalse(passwords.check_password("password", "not-a-hash"))
    def test_bad_token_does_not_raise(self):
        for value in ("x", "@@@.x", None):
            self.assertIsNone(tokens.verify(value))

if __name__ == "__main__": unittest.main()
