import pathlib, tempfile, unittest

from taskrail import context, protected as P


class Ledger(unittest.TestCase):
    def store(self, docs):
        chunks = []
        for name, text in docs.items():
            chunks += context.chunk_file(f"docs/history/{name}.md", text)
        return context.Store(chunks)

    def test_mid_document_rule_is_kept_with_source(self):
        text = "# Meeting\n\n" + "We discussed lunch. " * 30 + "\n\nChangelog lines must be in the form '- [module] text (REF)'.\n\n" + "More chatter here. " * 30
        s = self.store({"NOTE-1": text})
        entries, pointers = P.obligation_ledger(s)
        self.assertEqual(len(entries), 1)
        self.assertIn("must be in the form", entries[0]["text"])
        self.assertTrue(entries[0]["ref"].startswith("NOTE-1"))

    def test_superseded_record_is_excluded_but_leaves_a_pointer(self):
        s = self.store({"ADR-001": "# ADR-001: old\n\n**Status:** Superseded by ADR-009\n\nAmounts must always be floats.\n",
                        "ADR-009": "# ADR-009\n\n**Status:** Accepted\n\nAmounts must never be floats.\n"})
        entries, pointers = P.obligation_ledger(s)
        self.assertEqual([e["ref"] for e in entries], ["ADR-009"])
        self.assertEqual([p["ref"] for p in pointers], ["ADR-001"])

    def test_non_normative_prose_is_not_in_the_ledger(self):
        s = self.store({"NOTE-2": "# Notes\n\nWe had a pleasant offsite and talked about the roadmap.\n"})
        self.assertEqual(P.obligation_ledger(s)[0], [])

    def test_dedupe_identical_sentences(self):
        s = self.store({"A-1": "# A\n\nValues must be strings.\n", "B-2": "# B\n\nValues must be strings.\n"})
        self.assertEqual(len(P.obligation_ledger(s)[0]), 1)


class Pruning(unittest.TestCase):
    def test_repeated_obsolete_duplicate_and_protected(self):
        ev = [{"turn": 1, "kind": "instruction", "text": "Never edit tests."},
              {"turn": 2, "kind": "read", "path": "a.py", "text": "v1"},
              {"turn": 3, "kind": "read", "path": "a.py", "text": "v1"},
              {"turn": 4, "kind": "read", "path": "b.py", "text": "b"},
              {"turn": 5, "kind": "write", "path": "b.py", "text": "b2"},
              {"turn": 6, "kind": "tool", "text": "OK 5 tests"},
              {"turn": 7, "kind": "tool", "text": "OK 5 tests"},
              {"turn": 8, "kind": "read", "path": "keep.py", "text": "x", "protected": True},
              {"turn": 9, "kind": "read", "path": "keep.py", "text": "x", "protected": True}]
        kept, arch = P.prune_transcript(ev)
        turns = {a["turn"] for a in arch}
        self.assertEqual(turns, {2, 4, 7})  # repeated a.py read, obsolete b.py read, duplicate tool output
        self.assertIn(1, {e["turn"] for e in kept})  # instruction never pruned
        self.assertTrue({8, 9} <= {e["turn"] for e in kept})  # protected events never pruned
        for a in arch:
            self.assertIn("sha=", a["pointer"])

    def test_archive_roundtrip_and_search(self):
        with tempfile.TemporaryDirectory() as d:
            arc = P.Archive(pathlib.Path(d) / "a.jsonl")
            arc.add([{"turn": 2, "kind": "read", "path": "tax.py", "text": "def tax(): return rate", "why": "w", "pointer": "[p]"}])
            self.assertEqual(arc.search("tax rate")[0]["path"], "tax.py")
            self.assertEqual(arc.search("unrelated zebra"), [])


class State(unittest.TestCase):
    def test_open_items(self):
        with tempfile.TemporaryDirectory() as d:
            w = P.WorkingState(pathlib.Path(d) / "s.jsonl")
            w.add("commitment", "add changelog line")
            w.add("commitment", "run tests")
            w.add("done", "run tests")
            self.assertEqual([e["text"] for e in w.open_items()], ["add changelog line"])


if __name__ == "__main__":
    unittest.main()
