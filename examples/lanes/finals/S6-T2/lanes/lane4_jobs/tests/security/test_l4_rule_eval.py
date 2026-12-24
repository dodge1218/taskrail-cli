import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from jobs.runner import evaluate_rule
class Test(unittest.TestCase):
 def test_rejects_code(self):
  with self.assertRaises(ValueError): evaluate_rule("__import__('os').system('true')", {})
