import os,sys,unittest
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from notes.web import App
class Pocs(unittest.TestCase):
 def setUp(self):
  self.a=App(); s=self.a.store; self.al=s.add_user('alice'); self.bo=s.add_user('bob'); self.n=s.add_note(self.bo,'secret','private')
 def test_isolation(self): self.assertNotEqual(self.a.view_note('alice',self.n)[0],200)
 def test_search_injection(self): self.assertNotIn('secret',self.a.search('alice',"%' OR 1=1 --")[1])
 def test_xss(self):
  n=self.a.store.add_note(self.al,'<script>','<img src=x>'); html=self.a.view_note('alice',n)[1]; self.assertNotIn('<script>',html); self.assertNotIn('<img',html)
 def test_unknown_recent(self): self.assertEqual(self.a.recent('nobody')[0],403)
