import unittest

from confcheck.schema import validate

S = {"fields": {"id": {"type": "string", "required": True}, "qty": {"type": "int", "required": True}}}


class SchemaTests(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(validate({"id": "x", "qty": 1}, S), [])

    def test_missing(self):
        self.assertEqual(validate({"qty": 1}, S), ["id: required"])
