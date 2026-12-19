import unittest
from decimal import Decimal

from datamill.transform import filter_rows, total


class TransformTests(unittest.TestCase):
    def test_filter(self):
        self.assertEqual(filter_rows([{"k": "a"}, {"k": "b"}], k="a"), [{"k": "a"}])

    def test_total(self):
        self.assertEqual(total([{"v": "1.10"}, {"v": "2.20"}], "v"), Decimal("3.30"))
