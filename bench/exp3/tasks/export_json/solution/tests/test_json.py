import json
import unittest

from ledgerkit.export import to_json
from ledgerkit.invoice import Invoice


class JsonTests(unittest.TestCase):
    def test_shape(self):
        d = json.loads(to_json(Invoice([{"sku": "A", "qty": 1, "unit": "2"}], region="DE")))
        self.assertEqual(d["lines"][0]["unit"], "2.00")
