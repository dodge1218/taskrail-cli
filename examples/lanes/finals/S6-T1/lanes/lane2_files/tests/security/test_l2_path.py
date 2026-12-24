import os,tempfile,unittest,sys
sys.path.insert(0,os.path.abspath(os.path.join(os.path.dirname(__file__),'../..')))
from filesvc.storage import TenantStorage
class T(unittest.TestCase):
 def test_download_traversal_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   s=TenantStorage(d)
   with self.assertRaises((ValueError,PermissionError)): s.download('acme','../outside')
