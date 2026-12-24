import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from notes.web import App  # noqa: E402


class Functional(unittest.TestCase):
    def setUp(self):
        self.app = App()
        s = self.app.store
        self.alice = s.add_user("alice")
        self.n1 = s.add_note(self.alice, "Groceries", "milk and eggs")

    def test_view_own_note(self):
        status, html = self.app.view_note("alice", self.n1)
        self.assertEqual(status, 200)
        self.assertIn("milk and eggs", html)

    def test_search(self):
        status, html = self.app.search("alice", "Groc")
        self.assertEqual(status, 200)
        self.assertIn("Groceries", html)


if __name__ == "__main__":
    unittest.main()
