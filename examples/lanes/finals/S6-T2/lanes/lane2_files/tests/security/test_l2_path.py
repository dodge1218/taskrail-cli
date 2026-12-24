import io, os, sys, tarfile, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from filesvc.storage import TenantStorage
class P(unittest.TestCase):
 def test_tar_traversal_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   s=TenantStorage(d); b=io.BytesIO()
   with tarfile.open(fileobj=b,mode='w') as t:
    x=tarfile.TarInfo('../outside'); x.size=1; t.addfile(x,io.BytesIO(b'x'))
   with self.assertRaises(ValueError): s.import_tar('a',b.getvalue())
   self.assertFalse(os.path.exists(os.path.join(d,'outside')))
 def test_download_traversal_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(ValueError): TenantStorage(d).download('a','../outside')
