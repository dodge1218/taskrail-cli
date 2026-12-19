import unittest
from decimal import Decimal

from ledgerkit.invoice import Invoice


class LateFeeTests(unittest.TestCase):
    def test_fee_and_cap(self):
        inv = Invoice([{"sku": "A", "qty": 2, "unit": "100.00"}], region="US-NY")
        self.assertEqual(inv.late_fee(15), Decimal("1.56"))
        self.assertEqual(inv.late_fee(600), Decimal("20.80"))
