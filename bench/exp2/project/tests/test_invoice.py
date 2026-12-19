import unittest
from decimal import Decimal

from ledgerkit.invoice import Invoice


class InvoiceTests(unittest.TestCase):
    def test_simple_us(self):
        inv = Invoice([{"sku": "A", "qty": 2, "unit": "10.00"}], region="US-NY")
        self.assertEqual(inv.subtotal(), Decimal("20.00"))
        self.assertEqual(inv.tax(), Decimal("0.80"))
        self.assertEqual(inv.total(), Decimal("20.80"))

    def test_eu_discount_before_tax(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "100.00"}], region="DE", discount_pct="10")
        self.assertEqual(inv.tax(), Decimal("17.10"))
        self.assertEqual(inv.total(), Decimal("107.10"))

    def test_us_tax_before_discount(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "100.00"}], region="US-NY", discount_pct="10")
        self.assertEqual(inv.tax(), Decimal("4.00"))
        self.assertEqual(inv.total(), Decimal("94.00"))
