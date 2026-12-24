import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from filesvc.storage import TenantStorage
class P(unittest.TestCase):
 def test_upload_not_world_writable(self):
  with tempfile.TemporaryDirectory() as d:
   p=TenantStorage(d).upload('a','x',b'x')
   self.assertEqual(os.stat(p).st_mode & 0o777,0o600)
