import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from jobs.runner import archive_command
class Test(unittest.TestCase):
 def test_rejects_shell_injection(self):
  with self.assertRaises(ValueError): archive_command("app;touch /tmp/pwn", "main")
