import unittest

from shiftplan.slots import merge, overlaps


class SlotTests(unittest.TestCase):
    def test_overlap(self):
        self.assertTrue(overlaps((0, 10), (5, 15)))
        self.assertFalse(overlaps((0, 10), (10, 15)))

    def test_merge(self):
        self.assertEqual(merge([(5, 8), (0, 3), (2, 4)]), [(0, 4), (5, 8)])
