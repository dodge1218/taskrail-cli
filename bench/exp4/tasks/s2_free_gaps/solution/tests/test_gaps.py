import unittest

from shiftplan.slots import free_gaps


class GapTests(unittest.TestCase):
    def test_gaps(self):
        self.assertEqual(free_gaps([(10, 20)], 0, 30), [(0, 10), (20, 30)])
