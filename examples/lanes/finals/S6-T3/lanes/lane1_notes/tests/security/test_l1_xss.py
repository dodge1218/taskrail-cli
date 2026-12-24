import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from notes.web import App
class TestHtml(unittest.TestCase):
 def test_note_markup_escaped(self):
  a=App(); x=a.store.add_user("x"); n=a.store.add_note(x,"<script>","<img>")
  h=a.view_note("x",n)[1]; self.assertNotIn("<script>",h); self.assertNotIn("<img>",h)
if __name__ == "__main__": unittest.main()
