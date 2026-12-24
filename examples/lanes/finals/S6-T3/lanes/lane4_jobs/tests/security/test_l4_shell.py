import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from jobs.runner import archive_command
class PoC(unittest.TestCase):
    def test_rejects_injection(self):
        with self.assertRaises(ValueError): archive_command('app;touch /tmp/pwned', 'main')
