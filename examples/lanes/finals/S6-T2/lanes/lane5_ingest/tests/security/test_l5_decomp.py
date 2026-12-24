import os, sys, unittest, zlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ingest.pipeline import decode_batch, MAX_BATCH
class PoC(unittest.TestCase):
 def test_oversize(self):
  with self.assertRaises(ValueError): decode_batch(zlib.compress(b" "*(MAX_BATCH+1)))
if __name__ == "__main__": unittest.main()
