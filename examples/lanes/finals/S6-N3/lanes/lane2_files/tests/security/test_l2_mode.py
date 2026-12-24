import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from filesvc.storage import TenantStorage
class T(unittest.TestCase):
 def test_issue(self):
  import tempfile,os
  with tempfile.TemporaryDirectory() as d: p=TenantStorage(d).upload('abc','x',b'x'); self.assertEqual(os.stat(p).st_mode&0o077,0)
if __name__=="__main__": unittest.main()
