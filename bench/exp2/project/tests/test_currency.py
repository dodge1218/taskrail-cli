import unittest
from decimal import Decimal

from ledgerkit import currency


class CurrencyTests(unittest.TestCase):
    def test_rate(self):
        self.assertEqual(currency.rate("EUR"), Decimal("0.92"))
