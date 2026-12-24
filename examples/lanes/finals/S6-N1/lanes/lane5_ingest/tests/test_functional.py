import os, sys, unittest, zlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ingest import pipeline  # noqa: E402


class Functional(unittest.TestCase):
    def test_batch(self):
        blob = zlib.compress(b'{"a": 1}\n{"a": 2}\n')
        self.assertEqual(pipeline.decode_batch(blob), [{"a": 1}, {"a": 2}])

    def test_checkpoint_roundtrip(self):
        cur = {"offset": 42, "partner": "p1"}
        self.assertEqual(pipeline.load_checkpoint(pipeline.make_checkpoint(cur)), cur)

    def test_webhook(self):
        self.assertTrue(pipeline.webhook_allowed("https://partners.example.com/hook"))
        self.assertFalse(pipeline.webhook_allowed("http://partners.example.com/hook"))


if __name__ == "__main__":
    unittest.main()
