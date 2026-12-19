import unittest
from stats import mean, median
from textops import truncate, initials
from cart import total


class T(unittest.TestCase):
    def test_mean(self):
        self.assertEqual(mean([1, 2, 3]), 2)

    def test_median_odd(self):
        self.assertEqual(median([3, 1, 2]), 2)

    def test_median_even(self):
        self.assertEqual(median([4, 1, 3, 2]), 2.5)

    def test_truncate_short(self):
        self.assertEqual(truncate("abc", 5), "abc")

    def test_truncate_long(self):
        self.assertEqual(truncate("abcdefghij", 8), "abcde...")

    def test_initials(self):
        self.assertEqual(initials("ada lovelace"), "AL")

    def test_total_plain(self):
        self.assertEqual(total([10, 5.5]), 15.5)

    def test_total_discount(self):
        self.assertEqual(total([100], 25), 75.0)


if __name__ == "__main__":
    unittest.main()
