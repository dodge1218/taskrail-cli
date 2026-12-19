import unittest

from datamill.reader import _split


class SplitTests(unittest.TestCase):
    def test_split(self):
        self.assertEqual(_split(" a , b"), ["a", "b"])
