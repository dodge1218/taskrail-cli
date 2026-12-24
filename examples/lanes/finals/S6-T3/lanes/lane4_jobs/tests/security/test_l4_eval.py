import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from jobs.runner import evaluate_rule
class PoC(unittest.TestCase):
    def test_rejects_code(self):
        with self.assertRaises(ValueError): evaluate_rule("__import__('os').system('true')", {})
