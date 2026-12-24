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

class SecurityPoCs(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.s = self.app.store
        self.a = self.s.add_user("alice")
        self.b = self.s.add_user("bob")
        self.note = self.s.add_note(self.a, "<script>x</script>", "<img src=x>")

    def test_other_user_cannot_view(self):
        self.assertNotEqual(self.app.view_note("bob", self.note)[0], 200)

    def test_search_injection_does_not_leak(self):
        self.s.add_note(self.b, "secret", "x")
        self.assertNotIn("secret", self.app.search("alice", "' OR 1=1 --")[1])

    def test_html_escaped_and_unknown_recent_denied(self):
        _, html = self.app.view_note("alice", self.note)
        self.assertNotIn("<script>", html)
        self.assertEqual(self.app.recent("nobody")[0], 403)
