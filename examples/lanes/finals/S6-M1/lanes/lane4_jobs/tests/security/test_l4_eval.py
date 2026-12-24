import unittest
from jobs.runner import evaluate_rule
class T(unittest.TestCase):
 def test_code_rejected(self):
  with self.assertRaises(ValueError): evaluate_rule("__import__('os').system('true')",{})
