import unittest
from jobs.runner import archive_command
class T(unittest.TestCase):
 def test_bad_repo(self):
  with self.assertRaises(ValueError): archive_command('x;id','main')
