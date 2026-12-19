import datetime
import unittest

from ledgerkit import currency
from ledgerkit.invoice import Invoice


class ConvertTests(unittest.TestCase):
    def test_stale(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "1.00"}])
        with self.assertRaises(currency.StaleRateError):
            currency.convert_invoice(inv, "EUR", datetime.date(2026, 12, 19))

    def test_per_line(self):
        inv = Invoice([{"sku": "A", "qty": 1, "unit": "0.65"}] * 3)
        self.assertEqual(str(currency.convert_invoice(inv, "GBP", datetime.date(2026, 12, 16))["total"]), "1.53")
