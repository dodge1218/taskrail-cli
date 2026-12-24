import unittest
from ingest.pipeline import webhook_allowed
class P(unittest.TestCase):
 def test_suffix_host_rejected(self): self.assertFalse(webhook_allowed('https://partners.example.com.attacker.test/hook'))
