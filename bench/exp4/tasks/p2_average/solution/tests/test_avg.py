import unittest
from decimal import Decimal

from datamill.transform import average


class AvgTests(unittest.TestCase):
    def test_half(self):
        self.assertEqual(average([{"v": "0.00"}, {"v": "0.01"}], "v"), Decimal("0.01"))
