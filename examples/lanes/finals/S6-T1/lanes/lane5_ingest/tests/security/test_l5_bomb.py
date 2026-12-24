import unittest, zlib
from ingest.pipeline import decode_batch, MAX_BATCH
class P(unittest.TestCase):
 def test_bounded(self):
  with self.assertRaises(ValueError): decode_batch(zlib.compress(b' '*(MAX_BATCH+1)))
