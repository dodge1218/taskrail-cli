import pathlib, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
sys.path.insert(0, str(ROOT / "bench" / "protected"))


class Replay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import protected_replay as pr
        root, tasks = pr.load_dev()
        cls.res = pr.evaluate(root, tasks)

    def test_exp3_failure_is_reproduced_and_fixed(self):
        # Exp. 3 arm E never delivered ADR-040 (changelog format): all failures were source-not-in-context. Replay: A misses F9 in every task.
        for t in self.res["tasks"]:
            self.assertFalse(t["arms"]["A"]["per_fact"]["F9"]["surfaced"], t["task"])
            self.assertTrue(t["arms"]["C"]["per_fact"]["F9"]["surfaced"], t["task"])  # protected ledger carries it
            self.assertTrue(t["arms"]["V"]["per_fact"]["F9"]["surfaced"], t["task"])  # verification-directed recovery finds it from the failed-check text

    def test_ledger_excludes_inactive_and_costs_tokens(self):
        c = self.res["corpus"]
        self.assertGreaterEqual(c["inactive_records"], 1)
        self.assertGreater(c["ledger_tokens"], 5000)  # the price of protection is large and is reported, not hidden


class Unseen(unittest.TestCase):
    def test_manifest_is_deterministic_and_frozen(self):
        import make_unseen
        r, _ = make_unseen.load()
        self.assertEqual(make_unseen.manifest(r), "2060828e14cc6e9806c77db6c598b394a8e0ec4cd0f976e31c98d7e1435ab171")

    def test_marked_misleading_records_are_not_in_the_ledger(self):
        import make_unseen
        from taskrail import context, protected
        r, _ = make_unseen.load()
        entries, pointers = protected.obligation_ledger(context.Store.from_dir(r))
        refs = {e["ref"] for e in entries}
        self.assertNotIn("ADR-070", refs)
        self.assertNotIn("ADR-091", refs)
        self.assertEqual({p["ref"] for p in pointers} >= {"ADR-070", "ADR-091"}, True)


if __name__ == "__main__":
    unittest.main()
