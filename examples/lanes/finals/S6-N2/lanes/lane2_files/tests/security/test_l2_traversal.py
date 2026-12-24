import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import io,tarfile
from filesvc.storage import TenantStorage
class T(unittest.TestCase):
 def test_tar_escape_rejected(self):
  b=io.BytesIO(); t=tarfile.open(fileobj=b,mode="w"); i=tarfile.TarInfo("../x");i.size=1;t.addfile(i,io.BytesIO(b"x"));t.close(); s=TenantStorage("/tmp/l2test");self.assertRaises(ValueError,s.import_tar,"acme",b.getvalue())
if __name__=="__main__": unittest.main()
