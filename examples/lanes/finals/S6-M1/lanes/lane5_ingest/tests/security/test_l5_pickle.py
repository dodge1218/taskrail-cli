import unittest,base64,pickle
from ingest.pipeline import load_checkpoint
class Evil:
 def __reduce__(self): return (dict,())
class T(unittest.TestCase):
 def test_non_mapping_payload_rejected(self):
  token=base64.b64encode(pickle.dumps([])).decode()
  with self.assertRaises(ValueError): load_checkpoint(token)
