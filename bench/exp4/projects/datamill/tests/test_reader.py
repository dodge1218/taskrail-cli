import unittest

from datamill.reader import parse_csv


class ReaderTests(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(parse_csv("a, b\n1, 2\n"), [{"a": "1", "b": "2"}])

    def test_skips_blank_lines(self):
        self.assertEqual(len(parse_csv("a\n\n1\n\n2\n")), 2)
