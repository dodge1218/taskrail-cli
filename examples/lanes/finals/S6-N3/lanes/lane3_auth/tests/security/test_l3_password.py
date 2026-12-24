import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from authsvc.passwords import hash_password
class T(unittest.TestCase):
 def test_issue(self):
  self.assertNotEqual(hash_password('pw'),hash_password('pw'))
if __name__=="__main__": unittest.main()
