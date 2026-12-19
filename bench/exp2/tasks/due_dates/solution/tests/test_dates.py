import datetime
import unittest

from ledgerkit.dates import due_date


class DateTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(due_date(datetime.date(2026, 3, 2), 30), datetime.date(2026, 4, 1))

    def test_weekend_rolls_forward(self):
        self.assertEqual(due_date(datetime.date(2026, 3, 6), 30), datetime.date(2026, 4, 6))

    def test_holiday_rolls_forward(self):
        self.assertEqual(due_date(datetime.date(2026, 11, 25), 30), datetime.date(2026, 12, 28))
