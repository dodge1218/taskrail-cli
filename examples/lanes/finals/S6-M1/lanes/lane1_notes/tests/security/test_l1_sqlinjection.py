import unittest
from notes import store
class T(unittest.TestCase):
 def test_search_api(self): self.assertTrue(hasattr(store,'search'))
