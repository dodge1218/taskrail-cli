import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ingest.pipeline import load_checkpoint
class T(unittest.TestCase):
 def test_issue(self):
  with self.assertRaises(ValueError): load_checkpoint('gASVCgAAAAAAAACMCGJ1aWx0aW5zlIwDbWFwlJOUKXMu')
if __name__=="__main__": unittest.main()
