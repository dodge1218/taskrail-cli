import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ingest.pipeline import load_checkpoint
class T(unittest.TestCase):
 def test_invalid(self): self.assertRaises(ValueError,load_checkpoint,'not valid')
