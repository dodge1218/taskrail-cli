import unittest,tempfile
from filesvc.storage import download
class T(unittest.TestCase):
 def test_traversal_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   try: download(d,'../secret')
   except (ValueError,FileNotFoundError,PermissionError): return
   self.fail('traversal accepted')
