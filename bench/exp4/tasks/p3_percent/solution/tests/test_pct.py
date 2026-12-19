import unittest

from datamill.report import percent


class PctTests(unittest.TestCase):
    def test_small(self):
        self.assertEqual(percent(1, 800), "0.13%")
