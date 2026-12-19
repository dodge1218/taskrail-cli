import unittest

from confcheck.loader import load_all


class LoadAllTests(unittest.TestCase):
    def test_all(self):
        self.assertEqual(list(load_all("config")), ["a", "b"])
