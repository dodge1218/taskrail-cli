import unittest

from shiftplan.build import build


class NoOverlapTests(unittest.TestCase):
    def test_skip(self):
        r = build([{"person": "a", "day": "mon", "start": 0, "end": 60}, {"person": "a", "day": "mon", "start": 30, "end": 90}])
        self.assertEqual(len(r), 1)
