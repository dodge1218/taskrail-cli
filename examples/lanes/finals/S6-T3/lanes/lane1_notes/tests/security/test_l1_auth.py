import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from notes.web import App
class TestAuth(unittest.TestCase):
 def test_cannot_view_other_users_note(self):
  a=App(); x=a.store.add_user("x"); y=a.store.add_user("y"); n=a.store.add_note(y,"secret","body")
  self.assertNotEqual(a.view_note("x",n)[0],200)
if __name__ == "__main__": unittest.main()
