import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from notes.web import App
class T(unittest.TestCase):
 def test_issue(self):
  a=App(); x=a.store.add_user('x'); y=a.store.add_user('y'); n=a.store.add_note(x,'s','s'); self.assertNotEqual(a.view_note('y',n)[0],200)
if __name__=="__main__": unittest.main()
