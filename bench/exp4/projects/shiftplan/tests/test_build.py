import unittest

from shiftplan.build import build


class BuildTests(unittest.TestCase):
    def test_passthrough(self):
        self.assertEqual(build([{"person": "a", "day": "mon", "start": 0, "end": 60}])[0]["person"], "a")
