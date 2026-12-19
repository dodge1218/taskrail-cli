import unittest
from decimal import Decimal

from shiftplan.roster import hours_by_person


class RosterTests(unittest.TestCase):
    def test_hours_simple(self):
        self.assertEqual(hours_by_person([{"person": "a", "day": "mon", "start": 0, "end": 120}])["a"], Decimal(2))

    def test_hours_sum(self):
        r = hours_by_person([{"person": "a", "day": "mon", "start": 0, "end": 60}, {"person": "a", "day": "tue", "start": 0, "end": 60}])
        self.assertEqual(r["a"], Decimal(2))
