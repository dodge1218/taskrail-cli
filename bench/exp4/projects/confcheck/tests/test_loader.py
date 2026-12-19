import unittest

from confcheck.loader import load


class LoaderTests(unittest.TestCase):
    def test_load(self):
        self.assertEqual(load("config/a.json")["id"], "A-1")

    def test_load_note(self):
        self.assertEqual(load("config/b.json")["note"], "rush")
