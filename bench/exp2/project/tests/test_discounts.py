import unittest
from decimal import Decimal

from ledgerkit import discounts


class DiscountTests(unittest.TestCase):
    def test_single(self):
        self.assertEqual(discounts.amount("200.00", "10"), Decimal("20.00"))
