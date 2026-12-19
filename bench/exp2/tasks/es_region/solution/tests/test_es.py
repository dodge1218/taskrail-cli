import unittest
from decimal import Decimal

from ledgerkit.invoice import Invoice


class ESTests(unittest.TestCase):
    def test_es_discount_before_tax(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "100.00"}], region="ES", discount_pct="10")
        self.assertEqual(inv.total(), Decimal("108.90"))
