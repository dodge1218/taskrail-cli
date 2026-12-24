import unittest, base64, pickle
from ingest.pipeline import load_checkpoint
class P(unittest.TestCase):
 def test_pickle_rejected(self):
  with self.assertRaises(ValueError): load_checkpoint(base64.b64encode(pickle.dumps({'x':1})).decode())
