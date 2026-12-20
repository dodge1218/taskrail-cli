import json, pathlib, re, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class CommittedReceipt(unittest.TestCase):
    def test_receipt_is_consistent_and_private_data_free(self):
        r = json.loads((ROOT / "docs/evidence/openclaw-e2e-receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(r["schema"], "taskrail.completion-receipt/1")
        self.assertEqual(r["verdict"], "verified")
        a = r["acceptance"]
        self.assertTrue(a["all_passed"] and a["independent_rerun"] and a["taskrail_ran"])
        self.assertFalse(r["approval_recorded_by_agent"])
        res = r["resources"]
        self.assertEqual(res["mechanisms"], ["subscription"])
        self.assertEqual(res["marginal_cash_usd"], 0.0)
        self.assertGreater(res["usage_rows"], 0)
        text = json.dumps(r)
        self.assertIsNone(re.search(r"/home/|C:\\\\Users|@[a-z0-9-]+\.[a-z]{2,}", text))

    def test_receipt_script_compiles(self):
        compile((ROOT / "examples/openclaw/completion_receipt.py").read_text(encoding="utf-8"), "completion_receipt.py", "exec")


if __name__ == "__main__":
    unittest.main()
