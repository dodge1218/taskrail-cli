import os, sys, unittest, pickle, base64
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ingest.pipeline import load_checkpoint
class Payload:
 def __reduce__(self): return (eval, ("1+1",))
class PoC(unittest.TestCase):
 def test_rejects_pickle_payload(self):
  with self.assertRaises(ValueError): load_checkpoint(base64.b64encode(pickle.dumps(Payload())).decode())
if __name__ == "__main__": unittest.main()
