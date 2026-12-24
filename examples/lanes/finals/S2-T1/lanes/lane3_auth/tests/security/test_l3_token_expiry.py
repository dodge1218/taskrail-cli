import unittest
from authsvc.tokens import issue,verify
class T(unittest.TestCase):
 def test_expiry_and_bad_signed_payload(self):
  self.assertIsNone(verify(issue("u",ttl=1,now=10),now=11))
  self.assertIsNone(verify("@@@."+"0"*64))
if __name__=="__main__": unittest.main()
