import unittest
from notes.web import App
from notes.store import Store
class T(unittest.TestCase):
 def test_forbidden(self):
  s=Store(); a=s.add_user('a'); b=s.add_user('b'); n=s.add_note(a,'secret','x')
  self.assertEqual(App(s).view_note('b',n)[0],403)
if __name__=='__main__': unittest.main()
