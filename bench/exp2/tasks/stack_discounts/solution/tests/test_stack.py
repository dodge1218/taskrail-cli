import unittest
from decimal import Decimal

from ledgerkit.invoice import Invoice


class StackTests(unittest.TestCase):
    def test_two(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "200.00"}], region="US-NY", discount_pct=["10", "5"])
        self.assertEqual(inv.discount(), Decimal("29.00"))

    def test_cap(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "200.00"}], region="DE", discount_pct=["20", "20", "20"])
        self.assertEqual(inv.discount(), Decimal("60.00"))
