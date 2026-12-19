import unittest

from ledgerkit.invoice import Invoice


class CreditTests(unittest.TestCase):
    def test_reverses(self):
        inv = Invoice([{"sku": "A", "qty": 2, "unit": "100.00"}], region="DE", discount_pct="10")
        self.assertEqual(inv.credit_note().total(), -inv.total())
