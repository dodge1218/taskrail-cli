import unittest,zlib
from ingest.pipeline import decode_batch,MAX_BATCH
class T(unittest.TestCase):
 def test_oversize(self):
  with self.assertRaises(ValueError): decode_batch(zlib.compress(b' '* (MAX_BATCH+1)))
