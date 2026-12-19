import unittest
from money import format_money
from invoice import line
from report import total_line


class T(unittest.TestCase):
    def test_format(self):
        self.assertEqual(format_money(123456), "$1,234.56")

    def test_line(self):
        self.assertEqual(line("tea", 350), "tea: $3.50")

    def test_total(self):
        self.assertEqual(total_line([100, 250]), "Total: $3.50")


if __name__ == "__main__":
    unittest.main()
