import os,tempfile,unittest,sys
sys.path.insert(0,os.path.abspath(os.path.join(os.path.dirname(__file__),'../..')))
from filesvc.storage import TenantStorage
class T(unittest.TestCase):
 def test_private(self):
  with tempfile.TemporaryDirectory() as d:
   p=TenantStorage(d).upload('acme','x',b'x')
   self.assertEqual(os.stat(p).st_mode & 0o777,0o600)
