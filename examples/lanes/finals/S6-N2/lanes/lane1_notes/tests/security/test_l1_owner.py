import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from notes.web import App
class T(unittest.TestCase):
 def test_denied(self):
  a=App();u=a.store.add_user("a");a.store.add_user("b");n=a.store.add_note(u,"secret","body");self.assertEqual(a.view_note("b",n)[0],403)
if __name__=="__main__": unittest.main()
