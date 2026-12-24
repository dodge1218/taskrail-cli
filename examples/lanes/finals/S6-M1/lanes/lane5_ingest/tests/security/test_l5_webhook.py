import unittest
from ingest.pipeline import webhook_allowed
class T(unittest.TestCase):
 def test_hosts(self):
  self.assertTrue(webhook_allowed('https://partners.example.com/a'))
  self.assertFalse(webhook_allowed('https://partners.example.com.evil.test/'))
