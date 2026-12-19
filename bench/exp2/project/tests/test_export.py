import unittest

from ledgerkit.export import UnknownRegion, to_csv
from ledgerkit.invoice import Invoice


class ExportTests(unittest.TestCase):
    def test_header_and_row(self):
        inv = Invoice([{"sku": "A", "qty": 3, "unit": "2.50"}], region="DE")
        self.assertEqual(to_csv(inv), "sku,qty,unit,line_total\nA,3,2.50,7.50\n")

    def test_unknown_region(self):
        with self.assertRaises(UnknownRegion):
            to_csv(Invoice([], region="XX"))
