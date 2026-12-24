import os,sys,tempfile,tarfile,io,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from filesvc.storage import TenantStorage
class T(unittest.TestCase):
 def test_traversal(self):
  b=io.BytesIO()
  with tarfile.open(fileobj=b,mode='w') as t:
   i=tarfile.TarInfo('../escape'); i.size=1; t.addfile(i,io.BytesIO(b'x'))
  with tempfile.TemporaryDirectory() as d: self.assertRaises(ValueError,TenantStorage(d).import_tar,'a',b.getvalue())
