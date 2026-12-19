import copy, json, pathlib, tempfile, types, unittest

from taskrail import bounded, context

DOCS = {
    "docs/history/adr/ADR-009.md": "# ADR-009: Discount stacking (additive)\nStacked discounts are added as percentages. Status: SUPERSEDED by ADR-028.\n",
    "docs/history/adr/ADR-028.md": "# ADR-028: Discount stacking rules\nSupersedes ADR-009. Stacked discounts multiply, largest first, capped at max_discount_pct.\n",
    "docs/history/adr/ADR-017.md": "# ADR-017: Rounding\nAll money rounds half-even per line.\n",
    "docs/history/notes/NOTE-lunch.md": "# Lunch\nThe team lunch is on fridays. Pizza budget discussion, parking, badge colors.\n" * 5,
}


def mkroot():
    d = pathlib.Path(tempfile.mkdtemp())
    for rel, t in DOCS.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(t, encoding="utf-8")
    (d / "code.py").write_text("x = 1\n", encoding="utf-8")
    return d


class FakeAgent:
    """Scripted stand-in for router.Agent: records every prompt/tool list; no network, no spend."""
    def __init__(self, root, script):
        self.root, self.script, self.seen = pathlib.Path(root), list(script), []
        self.tools, self.guarded, self.system_text, self.tag = [], False, "", ""
        self.call_log, self.used = [], {"usd": 0}

    def call(self, msgs, prev=None, est=0):
        self.seen.append(dict(msgs=copy.deepcopy(msgs), tools=[t["name"] for t in self.tools], tag=self.tag))
        self.call_log.append({"tag": self.tag, "input": len(json.dumps(msgs)) // 4, "cached": 0, "write": 0, "output": 5, "usd": 0})
        return self.script.pop(0)

    def tool(self, name, args):
        if name == "write_file":
            (self.root / args["path"]).write_text(args["content"], encoding="utf-8")
            return "wrote"
        return "ok"

    def note(self, rec):
        pass


def text(t):
    return {"content": [{"type": "text", "text": t}], "stop_reason": "end_turn"}


def use(name, **args):
    return {"content": [{"type": "tool_use", "id": "t" + name, "name": name, "input": args}], "stop_reason": "tool_use"}


A = types.SimpleNamespace(mode="bounded", history_dir="docs/history", guarded_nodes=False, stats_file=None, max_turns=40, compact_at=50000)
TASK = "Goal: stack discounts in the invoice.\n\n1. Read the discount module.\n2. Implement stacking.\n3. Run the tests.\n"


class ContextTests(unittest.TestCase):
    def test_content_address_and_determinism(self):
        r = mkroot()
        a, b = context.Store.from_dir(r), context.Store.from_dir(r)
        self.assertEqual(sorted(a.chunks), sorted(b.chunks))
        self.assertEqual(context.assemble(a, "stacking discounts", 1000), context.assemble(b, "stacking discounts", 1000))

    def test_supersession_chain_surfaces_by_dependency(self):
        s = context.Store.from_dir(mkroot())
        hits = s.search("additive percentages", k=1)
        self.assertEqual(hits[0].doc, "ADR-009")
        self.assertIn("ADR-028", {c.doc for c in s.expand(hits)})  # ADR-009 mentions ADR-028 and ADR-028 mentions ADR-009

    def test_budget_bounds_the_view_and_overflow_becomes_references(self):
        s = context.Store.from_dir(mkroot())
        text_, shown, refs = context.assemble(s, "discount stacking rounding", 40)
        self.assertLessEqual(sum(context.est_tokens(s.chunks[c].text) for c in shown), 40)
        self.assertTrue(refs and "recall(ref=" in text_)

    def test_split_task(self):
        g, steps = bounded.split_task(TASK)
        self.assertEqual(g, "Goal: stack discounts in the invoice.")
        self.assertEqual(steps, ["Read the discount module.", "Implement stacking.", "Run the tests."])


class BoundedTests(unittest.TestCase):
    def run_script(self, script, **kw):
        r = mkroot()
        ag = FakeAgent(r, script)
        a = types.SimpleNamespace(**{**vars(A), **kw})
        rc = bounded.run(ag, a, TASK)
        return ag, rc

    def test_nodes_are_bounded_and_state_flows(self):
        ag, rc = self.run_script([text("read it"), text("implemented"), text("tests pass")])
        self.assertEqual(rc, 0)
        self.assertEqual(len(ag.seen), 3)
        for s in ag.seen:
            self.assertNotIn("Pizza budget", s["msgs"][0]["content"])  # irrelevant record not in the bounded view
            self.assertEqual(len(s["msgs"]), 1)  # fresh context per node
        self.assertIn("read it", ag.seen[1]["msgs"][0]["content"])  # earlier result carried as state

    def test_recall_is_code_only_and_counted(self):
        ag, _ = self.run_script([use("recall", query="rounding half even"), text("a"), text("b"), text("c")])
        self.assertEqual(len(ag.seen), 4)
        self.assertIn("half-even", json.dumps(ag.seen[1]["msgs"][-1]))

    def test_escalation_reruns_with_larger_view_then_full_history(self):
        ag, _ = self.run_script([use("escalate", reason="need rounding policy"), use("escalate", reason="still missing"), text("ok L2"), text("b"), text("c")])
        l0, l1, l2 = (s["msgs"][0]["content"] for s in ag.seen[:3])
        self.assertNotIn("INDEX OF ALL HISTORY", l0)
        self.assertIn("INDEX OF ALL HISTORY", l1)
        self.assertIn("FULL PROJECT HISTORY", l2)
        self.assertIn("A previous attempt", l1)

    def test_guarded_tool_only_on_mechanical_nodes_when_enabled(self):
        ag, _ = self.run_script([text("a"), text("b"), text("c")], guarded_nodes=True)
        has = [("run_plan" in s["tools"]) for s in ag.seen]
        self.assertEqual(has, [False, False, True])  # only "Run the tests." is mechanical
        ag2, _ = self.run_script([text("a"), text("b"), text("c")], guarded_nodes=False)
        self.assertFalse(any("run_plan" in s["tools"] for s in ag2.seen))

    def test_stats_file_records_accounting(self):
        f = pathlib.Path(tempfile.mkdtemp()) / "s.json"
        self.run_script([text("a"), text("b"), text("c")], stats_file=str(f))
        st = json.loads(f.read_text())
        self.assertEqual(st["mode"], "bounded")
        self.assertEqual(len(st["nodes"]), 3)
        self.assertEqual(len(st["calls"]), 3)

    def test_compaction_replaces_history_with_summary(self):
        big = text("x")
        ag = FakeAgent(mkroot(), [use("list_dir", path="."), text("SUMMARY: rounding is half-even"), text("done")])
        ag.call_log = []
        orig = ag.call

        def call(msgs, prev=None, est=0):
            d = orig(msgs, prev, est)
            ag.call_log[-1]["input"] = 60000 if len(ag.seen) == 1 else 100
            return d
        ag.call = call
        a = types.SimpleNamespace(**{**vars(A), "mode": "compact", "compact_at": 50000})
        self.assertEqual(bounded.run(ag, a, TASK), 0)
        self.assertEqual(len(ag.seen), 3)  # turn, compaction call, post-compaction turn
        self.assertIn("PROJECT MEMORY", ag.seen[0]["msgs"][0]["content"])
        post = ag.seen[2]["msgs"][0]["content"]
        self.assertNotIn("PROJECT MEMORY", post)
        self.assertIn("SUMMARY: rounding is half-even", post)
        del big


class IncrementalTests(unittest.TestCase):
    TASK2 = ("Goal: stack discounts.\n\n1. Implement stacking of discounts rules.\n2. Update the discount stacking tests.\n"
             "3. Document the rounding policy.\n4. Run the tests.\n")

    def run_inc(self, script, task=None, **kw):
        ag = FakeAgent(mkroot(), script)
        a = types.SimpleNamespace(**{**vars(A), "mode": "incremental", **kw})
        ag_call = ag.call

        def call(msgs, prev=None, est=0):
            d = ag_call(msgs, prev, est)
            ag.call_log[-1]["input"] = kw.get("fake_input", 100)
            return d
        ag.call = call
        return ag, bounded.run(ag, a, task or self.TASK2)

    def test_grouping_merges_same_working_set_and_mechanical_steps(self):
        store = context.Store.from_dir(mkroot())
        g = bounded.group_steps(store, ["Implement stacking of discounts rules.", "Update the discount stacking tests.", "Document the rounding policy.", "Run the tests."])
        self.assertEqual(g[0][:2], [0, 1])  # same records retrieved
        self.assertIn(3, sum(g, []))
        self.assertLess(len(g), 4)  # fewer groups than steps
        self.assertTrue(all(len(x) <= bounded.GROUP_MAX for x in g))

    def test_one_conversation_next_group_arrives_in_step_done_result(self):
        ag, rc = self.run_inc([use("step_done", summary="g1 done"), use("step_done", summary="g2 done"), text("final")])
        self.assertEqual(rc, 0)
        self.assertEqual(len(ag.seen), 3)
        self.assertEqual(len(ag.seen[2]["msgs"]), 5)  # append-only: user, asst, result, asst, result
        self.assertIn("GROUP COMPLETE", json.dumps(ag.seen[1]["msgs"][-1]))
        self.assertEqual(ag.seen[0]["msgs"][0], ag.seen[2]["msgs"][0])  # prefix never rewritten (cache-aware)

    def test_deltas_never_repeat_a_record(self):
        ag, _ = self.run_inc([use("step_done", summary="a"), use("step_done", summary="b"), text("f")])
        first = ag.seen[0]["msgs"][0]["content"]
        nxt = json.dumps(ag.seen[1]["msgs"][-1])
        import re
        for cid in re.findall(r"\[(c:[0-9a-f]{8}) ", first):
            self.assertNotIn(f"[{cid} ", nxt.replace("\\n", "\n"))

    def test_escalate_gives_wider_view_in_same_conversation(self):
        ag, _ = self.run_inc([use("escalate", reason="need discount history"), use("step_done", summary="a"), use("step_done", summary="b"), text("f")])
        self.assertIn("Wider history view", json.dumps(ag.seen[1]["msgs"][-1]))
        self.assertEqual(len(ag.seen[1]["msgs"]), 3)

    def test_model_that_stops_early_is_nudged_then_advanced_by_the_state_machine(self):
        ag, rc = self.run_inc([text("done?"), text("done?"), text("done?"), text("done?"), text("done?"), text("done?"), text("done?"), text("done?"), text("final")])
        self.assertEqual(rc, 0)
        self.assertIn("Continue: finish", json.dumps(ag.seen[1]["msgs"][-1]))

    def test_catalog_lists_every_record_once_in_the_opening_message(self):
        ag, _ = self.run_inc([use("step_done", summary="a"), use("step_done", summary="b"), text("f")], catalog=True)
        first = ag.seen[0]["msgs"][0]["content"]
        self.assertIn("CATALOG OF ALL PROJECT HISTORY RECORDS", first)
        for doc in ("ADR-009", "ADR-017", "ADR-028"):
            self.assertEqual(first.count(f"- {doc}:"), 1)
        ag2, _ = self.run_inc([use("step_done", summary="a"), use("step_done", summary="b"), text("f")])
        self.assertNotIn("CATALOG", ag2.seen[0]["msgs"][0]["content"])

    def test_deterministic_rebuild_when_context_grows(self):
        f = pathlib.Path(tempfile.mkdtemp()) / "s.json"
        ag, _ = self.run_inc([use("list_dir", path="."), use("step_done", summary="g1 ok"), use("step_done", summary="g2"), text("f")], fake_input=90000, stats_file=str(f))
        st = json.loads(f.read_text())
        self.assertGreaterEqual(st["rebuilds"], 1)
        self.assertEqual(len(ag.seen[1]["msgs"]), 1)  # rebuilt: fresh single message built from state


if __name__ == "__main__":
    unittest.main()
