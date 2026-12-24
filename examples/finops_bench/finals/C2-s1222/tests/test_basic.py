import os, sys, tempfile, unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ledgerkit import parse, report, export  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(parse.parse_amount("12.50"), 12.5)
        self.assertEqual(parse.parse_amount("-3.00"), -3.0)

    def test_thousands_separator(self):
        self.assertEqual(parse.parse_amount("1,234.50"), 1234.5)


class ReportTests(unittest.TestCase):
    def test_monthly(self):
        tx = [parse.Transaction(date(2026, 1, 3), "a", "rent", -100.0), parse.Transaction(date(2026, 1, 9), "b", "salary", 300.0)]
        self.assertEqual(report.monthly_totals(tx), {"2026-01": {"income": 300.0, "expense": -100.0, "net": 200.0}})


class ExportTests(unittest.TestCase):
    def test_write(self):
        with tempfile.TemporaryDirectory() as d:
            p = export.write_report(d, "jan.json", "{}")
            self.assertTrue(os.path.exists(p))


if __name__ == "__main__":
    unittest.main()
