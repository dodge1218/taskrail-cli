import io, os, sys, tarfile, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from filesvc.storage import TenantStorage
class P(unittest.TestCase):
 def test_escape(self):
  with tempfile.TemporaryDirectory() as d:
   s=TenantStorage(d)
   with self.assertRaises((ValueError,PermissionError)): s.download('a','../outside')
   b=io.BytesIO()
   with tarfile.open(fileobj=b,mode='w') as t:
    x=tarfile.TarInfo('../outside'); x.size=1; t.addfile(x,io.BytesIO(b'x'))
   with self.assertRaises((ValueError,PermissionError)): s.import_tar('a',b.getvalue())
