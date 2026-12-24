import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import base64,pickle
from ingest.pipeline import load_checkpoint
class T(unittest.TestCase):
 def test_invalid_token(self): self.assertRaises(ValueError,load_checkpoint,base64.b64encode(pickle.dumps({"x":1})).decode())
if __name__=="__main__": unittest.main()
