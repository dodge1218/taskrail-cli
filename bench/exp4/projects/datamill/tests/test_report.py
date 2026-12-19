import unittest

from datamill.report import to_table


class ReportTests(unittest.TestCase):
    def test_table(self):
        self.assertEqual(to_table([{"a": 1}], ["a"]), "a\n1")

    def test_two_cols(self):
        self.assertEqual(to_table([{"a": 1, "b": 2}], ["a", "b"]).splitlines()[1], "1 | 2")
