import io, os, tarfile, tempfile, unittest
from filesvc.storage import TenantStorage
class Security(unittest.TestCase):
 def setUp(self): self.tmp=tempfile.TemporaryDirectory(); self.s=TenantStorage(self.tmp.name)
 def tearDown(self): self.tmp.cleanup()
 def test_download_traversal_rejected(self):
  self.s.upload('victim','secret',b'x')
  with self.assertRaises(ValueError): self.s.download('attacker','../victim/secret')
 def test_tar_traversal_rejected(self):
  b=io.BytesIO()
  with tarfile.open(fileobj=b,mode='w') as t:
   i=tarfile.TarInfo('../outside'); i.size=1; t.addfile(i,io.BytesIO(b'x'))
  with self.assertRaises(ValueError): self.s.import_tar('acme',b.getvalue())
 def test_private_modes(self):
  p=self.s.upload('acme','x',b'x')
  self.assertEqual(os.stat(p).st_mode & 0o777,0o600)
if __name__=='__main__': unittest.main()
