import unittest
from decimal import Decimal

from ledgerkit.invoice import Invoice


class RoundingTests(unittest.TestCase):
    def test_lines_rounded_half_even_then_summed(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "0.125"}] * 3, region="US-NY")
        self.assertEqual(inv.subtotal(), Decimal("0.36"))
