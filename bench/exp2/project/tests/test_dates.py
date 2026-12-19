import datetime
import unittest

from ledgerkit.dates import due_date


class DateTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(due_date(datetime.date(2026, 3, 2), 30), datetime.date(2026, 4, 1))
