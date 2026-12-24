import unittest
from notes.web import view_note
class T(unittest.TestCase):
 def test_view_api(self): self.assertTrue(callable(view_note))
