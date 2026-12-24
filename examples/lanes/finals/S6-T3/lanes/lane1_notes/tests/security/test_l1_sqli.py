import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from notes.web import App
class TestSearch(unittest.TestCase):
 def test_term_cannot_escape_query(self):
  a=App(); x=a.store.add_user("x"); y=a.store.add_user("y"); a.store.add_note(y,"private","body")
  self.assertNotIn("private", a.search("x", "' OR 1=1 --")[1])
if __name__ == "__main__": unittest.main()
