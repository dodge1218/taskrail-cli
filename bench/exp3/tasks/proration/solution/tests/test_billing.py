import datetime as d
import unittest
from decimal import Decimal

from ledgerkit.billing import prorated_amount


class BillingTests(unittest.TestCase):
    def test_feb(self):
        self.assertEqual(prorated_amount("30.00", d.date(2026, 2, 15), d.date(2026, 2, 20)), Decimal("15.00"))

    def test_jan(self):
        self.assertEqual(prorated_amount("30.00", d.date(2026, 1, 16), d.date(2026, 1, 20)), Decimal("15.48"))
