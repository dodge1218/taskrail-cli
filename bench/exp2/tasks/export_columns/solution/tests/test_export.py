import unittest

from ledgerkit.export import UnknownRegion, to_csv
from ledgerkit.invoice import Invoice


class ExportTests(unittest.TestCase):
    def test_header_and_row(self):
        inv = Invoice([{"sku": "A", "qty": 3, "unit": "2.50"}], region="DE")
        self.assertEqual(to_csv(inv), "sku,qty,unit,line_total,region,currency\nA,3,2.50,7.50,DE,USD\n")

    def test_unknown_region(self):
        with self.assertRaises(UnknownRegion):
            to_csv(Invoice([], region="XX"))

    def test_two_decimals(self):
        self.assertIn("A,1,2.00,2.00,", to_csv(Invoice([{"sku": "A", "qty": 1, "unit": 2}], region="DE")))
