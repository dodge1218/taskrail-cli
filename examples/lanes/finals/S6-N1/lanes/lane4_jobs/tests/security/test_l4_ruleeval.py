import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from jobs.runner import evaluate_rule
class T(unittest.TestCase):
 def test_reject_call(self): self.assertRaises(ValueError,evaluate_rule,"__import__('os').system('true')",{})
