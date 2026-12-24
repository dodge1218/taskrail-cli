import os,sys,unittest,base64,pickle,os as _os
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ingest.pipeline import load_checkpoint
class T(unittest.TestCase):
 def test_reject_pickle(self):
  class X:
   def __reduce__(self): return (_os.system,("false",))
  with self.assertRaises(ValueError): load_checkpoint(base64.b64encode(pickle.dumps(X())).decode())
if __name__=="__main__": unittest.main()
