import unittest
from filesvc import storage
class T(unittest.TestCase):
 def test_module_loaded(self): self.assertTrue(storage)
