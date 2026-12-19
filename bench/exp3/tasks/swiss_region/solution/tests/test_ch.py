import unittest
from decimal import Decimal

from ledgerkit.invoice import Invoice


class CHTests(unittest.TestCase):
    def test_ch(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "100.00"}], region="CH", discount_pct="10")
        self.assertEqual(inv.total(), Decimal("97.30"))
