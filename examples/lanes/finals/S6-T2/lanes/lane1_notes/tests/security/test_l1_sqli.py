import unittest
from notes.store import Store
class T(unittest.TestCase):
 def test_term_is_data(self):
  s=Store(); a=s.add_user('a'); b=s.add_user('b'); s.add_note(a,'alpha',''); s.add_note(b,'secret','')
  self.assertEqual(s.search(a,"' OR 1=1 --"),[])
if __name__=='__main__': unittest.main()
