import unittest

from confcheck.schema import validate


class DateTests(unittest.TestCase):
    def test_date(self):
        s = {"fields": {"d": {"type": "date", "required": True}}}
        self.assertEqual(validate({"d": "2026-01-05"}, s), [])
        self.assertTrue(validate({"d": "20260105"}, s))
