import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from authsvc import passwords, tokens  # noqa: E402


class Functional(unittest.TestCase):
    def test_token_roundtrip(self):
        self.assertEqual(tokens.verify(tokens.issue("alice")), "alice")

    def test_tampered_token(self):
        t = tokens.issue("alice")
        self.assertIsNone(tokens.verify(t[:-1] + ("0" if t[-1] != "0" else "1")))

    def test_passwords(self):
        h = passwords.hash_password("hunter22")
        self.assertTrue(passwords.check_password("hunter22", h))
        self.assertFalse(passwords.check_password("hunter23", h))


if __name__ == "__main__":
    unittest.main()
