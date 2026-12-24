import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from ingest.pipeline import webhook_allowed
class PoC(unittest.TestCase):
 def test_rejects_suffix_host(self): self.assertFalse(webhook_allowed("https://partners.example.com.evil.test/hook"))
if __name__ == "__main__": unittest.main()
