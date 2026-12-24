import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc.tokens import issue,verify
class T(unittest.TestCase):
 def test_expired(self): self.assertIsNone(verify(issue("a",ttl=1,now=10),now=12))
if __name__=="__main__": unittest.main()
