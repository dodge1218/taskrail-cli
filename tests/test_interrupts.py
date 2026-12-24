import json, pathlib, sys, tempfile, types, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from taskrail import bounded, context, interrupts as I  # noqa: E402
import test_bounded as TB  # noqa: E402

RULE = "Every behaviour change needs a line under the '## Unreleased' heading in CHANGELOG.md in the form '- [module] description (REF)', where module is the module."


def project():
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "docs/history/adr").mkdir(parents=True)
    (d / "docs/history/adr/ADR-040.md").write_text("# ADR-040: Changelog\n\n## Decision\n\n" + RULE + "\n", encoding="utf-8")
    (d / "docs/history/adr/ADR-001.md").write_text("# ADR-001: Misc\n\nThe settings.json file must be valid JSON at all times.\n", encoding="utf-8")
    (d / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n", encoding="utf-8")
    (d / "settings.json").write_text("{}", encoding="utf-8")
    (d / "ledgerkit").mkdir()
    (d / "ledgerkit/tax.py").write_text("x = 1\n", encoding="utf-8")
    return d


class Primitives(unittest.TestCase):
    def test_obligations_name_existing_files_only(self):
        d = project()
        obs = I.extract_obligations(context.Store.from_dir(d), d)
        self.assertIn("CHANGELOG.md", {o.file for o in obs})
        self.assertNotIn("nonexistent.md", {o.file for o in obs})
        (d / "CHANGELOG.md").unlink()
        self.assertNotIn("CHANGELOG.md", {o.file for o in I.extract_obligations(context.Store.from_dir(d), d)})

    def test_template_is_strict_about_ids_and_ignores_ordinary_quotes(self):
        rx = I.template_regex(RULE)
        self.assertTrue(rx.match("- [tax] round once (ADR-031)"))
        self.assertTrue(rx.match("- [tax] round once (TKT-244, ADR-023)"))
        self.assertTrue(rx.match("- [tax] round once (SES-2026-11-24)"))
        self.assertFalse(rx.match("- [tax] round once (half-even rounding)"))
        self.assertFalse(rx.match("- round once (ADR-031)"))
        self.assertIsNone(I.template_regex("The 'settings.json' file is read at start."))

    def test_untouched_vs_nonconforming_vs_ok(self):
        d = project()
        obs = I.extract_obligations(context.Store.from_dir(d), d)
        base = dict(run="r", task="tax rounding", done=True)
        untouched = I.d_obligation_untouched(I.RunView(changed=("ledgerkit/tax.py",), **base), obs)
        self.assertIn("CHANGELOG.md", {s.kind for s in untouched})
        bad = I.d_template_nonconformance(I.RunView(changed=("ledgerkit/tax.py", "CHANGELOG.md"), added={"CHANGELOG.md": ["- [tax] round (half-even)"]}, **base), obs)
        self.assertEqual([s.kind for s in bad], ["CHANGELOG.md"])
        ok = I.d_template_nonconformance(I.RunView(changed=("CHANGELOG.md",), added={"CHANGELOG.md": ["- [tax] round (ADR-031)"]}, **base), obs)
        self.assertEqual(ok, [])
        self.assertEqual(I.d_obligation_untouched(I.RunView(changed=("CHANGELOG.md",), **base), obs), [])  # no code change -> no absence signal
        self.assertEqual(I.d_obligation_untouched(I.RunView(changed=("ledgerkit/tax.py",), run="r", task="t", done=False), obs), [])  # not finished yet

    def test_accumulator_reinforce_decay_dismiss(self):
        acc, s = I.Accumulator(half_life=1), I.Signal("x", "r", "k", ["e"], 1.0, 0.5)
        acc.add(s)
        one = acc.items[s.key]["score"]
        acc.add(s)
        self.assertGreater(acc.items[s.key]["score"], one)  # reinforcement
        acc.advance(1)
        self.assertAlmostEqual(acc.items[s.key]["score"], (1 - 0.25) / 2)  # decay by half
        acc.dismiss(s.key, "counter-evidence")
        self.assertIsNone(acc.add(s))
        self.assertEqual(acc.hot(I.Thresholds(0.0)), [])

    def test_thresholds_adapt_transparently_and_pinned_never_move(self):
        th = I.Thresholds(base=0.5, pinned={"mandatory"})
        summ = {"noisy": dict(fired=10, precision=0.1, missed=0), "good": dict(fired=10, precision=0.9, missed=2), "mandatory": dict(fired=10, precision=0.0, missed=0),
                "few": dict(fired=3, precision=0.0, missed=0)}
        ch = th.adapt(summ)
        self.assertEqual(ch, {"noisy": (0.5, 0.55), "good": (0.5, 0.45)})
        self.assertEqual(th.get("mandatory"), 0.5)
        self.assertEqual(th.get("few"), 0.5)

    def test_pinned_detector_survives_adapt_under_source_kind_keys(self):
        # OutcomeLog rows written by the bounded supervisor use "source:kind" labels (bounded.py), while the
        # supervisor pins bare detector names. A pinned detector must not move under either spelling.
        th = I.Thresholds(base=0.5, pinned={"template_nonconformance", "command_failing"})
        summ = {"template_nonconformance:work": dict(fired=10, precision=0.0, missed=0),
                "command_failing:work": dict(fired=10, precision=0.9, missed=3),
                "objective_drift:work": dict(fired=10, precision=0.1, missed=0)}
        ch = th.adapt(summ)
        self.assertEqual(ch, {"objective_drift:work": (0.5, 0.55)})
        self.assertEqual(th.get("template_nonconformance:work"), 0.5)
        self.assertEqual(th.get("command_failing:work"), 0.5)

    def test_a_learned_threshold_is_the_one_the_decision_uses(self):
        # PR #1 follow-up: thresholds were learned and gated under "source:kind" but `hot` read them under "source"
        th = I.Thresholds(base=0.5)
        self.assertEqual(th.adapt({"objective_drift:work": dict(fired=10, precision=0.9, missed=2)}), {"objective_drift:work": (0.5, 0.45)})
        def hot(weight, kind="work"):
            acc = I.Accumulator(); acc.add(I.Signal("objective_drift", "r", kind, ["e"], 1.0, weight)); return len(acc.hot(th))
        self.assertEqual((hot(0.46), hot(0.45), hot(0.44), hot(0.46, "other")), (1, 1, 0, 0))  # lowered for this kind only
        th.per["objective_drift:work"] = 0.8
        self.assertEqual(hot(0.7), 0)  # raised
        self.assertEqual(I.Thresholds(0.5, per={"objective_drift": 0.3}).get("objective_drift:work"), 0.3)  # a bare name covers its kinds

    def test_budget_tree_charges_ancestors_reserve_and_depth(self):
        root = I.BudgetNode("lane", 1000, review_reserve=0.2, max_depth=2)
        kid = root.spawn("review", 600)
        grand = kid.spawn("sub", 300)
        grand.charge(200, "review")
        self.assertEqual((root.used, kid.used, grand.used), (200, 200, 200))  # descendants charged against the aggregate parent
        self.assertEqual(root.available("work"), 600)  # 1000-200-200 reserve
        self.assertEqual(root.available("review"), 800)
        with self.assertRaises(I.OverBudget):
            root.charge(700, "work")
        with self.assertRaises(RecursionError):
            grand.spawn("too deep", 10)

    def test_executive_cheapest_first_continue_and_no_unbounded_escalation(self):
        b = I.BudgetNode("lane", 100000)
        ex = I.Executive(b)
        sig = I.Signal("d", "r", "k", ["e"], 0.9, 0.9, recommend=("retrieve", "independent_review"))
        self.assertEqual(ex.decide([sig])[0].kind, "retrieve")
        self.assertEqual(ex.decide([sig])[0].kind, "independent_review")
        self.assertEqual(ex.decide([sig])[0].kind, "ask_human")  # still hot after everything recommended
        self.assertEqual(ex.decide([sig])[0].kind, "continue")  # nothing left; do not loop
        self.assertEqual(I.Executive(b).decide([])[0].kind, "continue")
        tiny = I.Executive(I.BudgetNode("lane", 100))
        self.assertEqual(tiny.decide([sig])[0].kind, "continue")  # cannot afford -> explicit continue

    def test_outcome_log_summary(self):
        log = I.OutcomeLog()
        for o in ("true_positive", "false_alarm", "false_alarm"):
            log.add(source="a", outcome=o, cost=10)
        log.add(source="a", outcome="missed")
        s = log.summary()["a"]
        self.assertEqual((s["fired"], s["missed"], s["cost"]), (3, 1, 30))
        self.assertAlmostEqual(s["precision"], 1 / 3)

    def test_repeated_failure_and_unverified_claim_and_disagreement(self):
        ev = [dict(name="bash", input={"c": "x"}, err=True)] * 3
        self.assertEqual(I.d_repeated_failure(I.RunView(run="r", events=tuple(ev)))[0].source, "repeated_failure")
        self.assertEqual(I.d_repeated_failure(I.RunView(run="r", events=tuple(ev[:2]))), [])
        edit = [dict(name="write_file", input={"path": "a.py"}), dict(name="bash", input={"c": "ls"})]
        self.assertTrue(I.d_unjustified_confidence(I.RunView(run="r", events=tuple(edit), final_text="All tests pass.", done=True)))
        edit.append(dict(name="bash", input={"c": "python -m unittest"}))
        self.assertFalse(I.d_unjustified_confidence(I.RunView(run="r", events=tuple(edit), final_text="All tests pass.", done=True)))
        self.assertTrue(I.d_evidence_disagreement(I.RunView(run="r"), {"worker_tests": True, "independent_check": False}))
        self.assertFalse(I.d_evidence_disagreement(I.RunView(run="r"), {"a": True, "b": True}))


class InRun(unittest.TestCase):
    TASK = "Goal: change tax.\n\n1. Change the tax module.\n2. Run the tests.\n"

    def run_it(self, script, root, **kw):
        ag = TB.FakeAgent(root, script)
        a = types.SimpleNamespace(**{**vars(TB.A), "mode": "incremental", "interrupts": True, **kw})
        rc = bounded.run(ag, a, self.TASK)
        return ag, rc

    def test_finish_is_held_once_when_a_required_file_is_untouched(self):
        d = project()
        s = [TB.use("write_file", path="ledgerkit/tax.py", content="x = 2\n"), TB.use("step_done", summary="done"), TB.use("step_done", summary="done2"),
             TB.use("step_done", summary="again"), TB.text("final")]
        ag, rc = self.run_it(s, d)
        held = json.dumps([m for x in ag.seen for m in x["msgs"]])
        self.assertIn("BEFORE YOU FINISH", held)
        self.assertIn("CHANGELOG.md", held)
        self.assertEqual(json.dumps(ag.seen[-1]["msgs"]).count("BEFORE YOU FINISH"), 1)  # in the final conversation the hold appears exactly once
        self.assertEqual(rc, 0)  # second step_done completes: the hold happens at most once

    def test_no_interrupt_when_the_required_entry_is_present_and_conforms(self):
        d = project()
        s = [TB.use("write_file", path="ledgerkit/tax.py", content="x = 2\n"), TB.use("write_file", path="CHANGELOG.md", content="# C\n\n## Unreleased\n- [tax] new (ADR-031)\n"),
             TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.text("final")]
        ag, rc = self.run_it(s, d)
        self.assertNotIn("BEFORE YOU FINISH", json.dumps([m for x in ag.seen for m in x["msgs"]]))
        self.assertEqual(rc, 0)

    def test_priors_silence_a_known_noisy_label_but_not_the_pinned_template_class(self):
        d = project()
        pri = d / "pri.json"
        pri.write_text(json.dumps({"obligation_untouched:CHANGELOG.md": 0.95}), encoding="utf-8")
        s = [TB.use("write_file", path="ledgerkit/tax.py", content="x = 2\n"), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.text("final")]
        ag, rc = self.run_it(s, d, interrupt_priors=str(pri))
        self.assertNotIn("BEFORE YOU FINISH", json.dumps([m for x in ag.seen for m in x["msgs"]]))
        pri.write_text(json.dumps({"command_failing:x": 0.95, "template_nonconformance": 0.95, "objective_drift:x": 0.95}), encoding="utf-8")
        a = types.SimpleNamespace(**{**vars(TB.A), "supervise": "event", "interrupt_priors": str(pri)})
        th = bounded._Supervisor(TB.FakeAgent(d, []), a, bounded.context.Store.from_dir(d, "docs/history"), "t", {}).th
        self.assertEqual([th.get(k) for k in ("command_failing:x", "template_nonconformance:y", "objective_drift:x")], [0.5, 0.5, 0.95])

    def test_flag_off_changes_nothing(self):
        d = project()
        s = [TB.use("write_file", path="ledgerkit/tax.py", content="x = 2\n"), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.text("final")]
        ag, rc = self.run_it(s, d, interrupts=False)
        self.assertNotIn("BEFORE YOU FINISH", json.dumps([m for x in ag.seen for m in x["msgs"]]))


if __name__ == "__main__":
    unittest.main()


class FakeReviewer(TB.FakeAgent):
    def __init__(self, root, verdicts, tier):
        super().__init__(root, [])
        self.verdicts, self.tier = verdicts, tier

    def call(self, msgs, prev=None, est=0):
        self.seen.append(dict(msgs=msgs, tier=self.tier, tag=self.tag))
        self.call_log.append({"tag": self.tag, "input": 50, "cached": 0, "write": 0, "output": 5, "usd": 0})
        self.used["tokens"] = self.used.get("tokens", 0) + 55
        return {"content": [{"type": "text", "text": self.verdicts.pop(0) if self.verdicts else "VERDICT: OK"}], "stop_reason": "end_turn"}


def supervised(root, script, mode, verdicts=(), **kw):
    ag = TB.FakeAgent(root, script)
    ag.used = {"tokens": 0, "usd": 0}
    made = []

    def mk(tier):
        r = FakeReviewer(root, list(verdicts), tier)
        made.append(r)
        return r
    ag.make_reviewer = mk
    a = types.SimpleNamespace(**{**vars(TB.A), "mode": "incremental", "supervise": mode, **kw})
    rc = bounded.run(ag, a, InRun.TASK)
    return ag, rc, made


WRITE = lambda: TB.use("write_file", path="ledgerkit/tax.py", content="x = 2\n")  # noqa: E731


class Supervision(unittest.TestCase):
    def test_none_adds_no_calls_and_no_hold(self):
        ag, rc, made = supervised(project(), [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.text("f")], "none")
        self.assertEqual((rc, made), (0, []))

    def test_self_review_holds_once_without_a_reviewer(self):
        ag, rc, made = supervised(project(), [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.use("step_done", summary="c"), TB.text("f")], "self")
        self.assertIn("re-read the task requirements", json.dumps(ag.seen[-1]["msgs"]))
        self.assertEqual((rc, made), (0, []))

    def test_continuous_reviews_after_work_turns_and_appends_issues(self):
        ag, rc, made = supervised(project(), [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.text("f")], "continuous", ["VERDICT: ISSUES\n- tax rounding"])
        self.assertEqual(len(made[0].seen), 1)  # one work turn -> one review; step_done turns are not reviewed
        self.assertIn("[INDEPENDENT REVIEWER] VERDICT: ISSUES", json.dumps(ag.seen[1]["msgs"]))

    def test_raw_reviewer_verdicts_are_preserved_in_the_stats_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            sf = str(pathlib.Path(d) / "stats.json")
            supervised(project(), [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.text("f")], "continuous", ["VERDICT: ISSUES\n- the cap is not enforced"], stats_file=sf)
            iv = json.loads(pathlib.Path(sf).read_text(encoding="utf-8"))["interventions"]
        self.assertIn("the cap is not enforced", iv[0]["verdict"])  # full text kept so verdicts can be graded later, not approximated from length

    def test_periodic_reviews_at_every_boundary_and_holds_once_on_issues_at_the_end(self):
        s = [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.use("step_done", summary="c"), TB.text("f")]
        ag, rc, made = supervised(project(), s, "periodic", ["VERDICT: ISSUES\n- x"])
        self.assertIn("INDEPENDENT REVIEWER (periodic)", json.dumps(ag.seen[-1]["msgs"]))
        self.assertEqual(rc, 0)

    def test_adaptive_retrieves_first_then_reviews_on_the_stronger_tier_then_stops(self):
        s = [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.use("step_done", summary="c"), TB.use("step_done", summary="d"), TB.text("f")]
        ag, rc, made = supervised(project(), s, "adaptive", ["VERDICT: ISSUES\n- CHANGELOG.md has no entry"])
        last = json.dumps(ag.seen[-1]["msgs"])
        self.assertEqual(last.count("BEFORE YOU FINISH"), 2)  # hold 1 (deterministic retrieve) and hold 2 (independent review)
        self.assertIn("INDEPENDENT REVIEWER (mid)", last)  # importance 0.9 -> stronger tier
        self.assertEqual([r.tier for r in made], ["mid"])
        self.assertEqual(rc, 0)  # a third finish is never held

    def test_event_mode_never_calls_a_reviewer(self):
        ag, rc, made = supervised(project(), [WRITE(), TB.use("step_done", summary="a"), TB.use("step_done", summary="b"), TB.use("step_done", summary="c"), TB.text("f")], "event")
        self.assertEqual(made, [])


class Allocation(unittest.TestCase):
    def test_plan_maps_action_to_performer_context_and_budget(self):
        b = I.BudgetNode("lane", 100000, review_reserve=0.05)
        al = I.Allocator(b)
        low = I.Signal("d", "r", "k", ["REC", "text"], 0.5, 0.9)
        high = I.Signal("d", "r", "k2", ["REC", "text"], 0.9, 0.9)
        self.assertEqual(al.plan(I.Action("retrieve", "r", [low])).performer, "code")
        self.assertEqual(al.plan(I.Action("independent_review", "r", [low])).performer, "cheap")
        p = al.plan(I.Action("independent_review", "r", [high]))
        self.assertEqual((p.performer, p.role, p.context["worker_reasoning"]), ("mid", "review", False))  # independence: the worker's reasoning is not passed on
        tiny = I.Allocator(I.BudgetNode("lane", 1000))
        self.assertEqual(tiny.plan(I.Action("independent_review", "r", [high])).action, "continue")  # cannot afford -> explicit stop

    def test_a_prohibition_is_not_an_obligation_and_editing_the_forbidden_file_is_the_signal(self):
        d = project()
        (d / "config").mkdir()
        (d / "config/requests.json").write_text("[]", encoding="utf-8")
        (d / "docs/history/adr/ADR-004.md").write_text("# ADR-004: Exports\n\nWhen staff changes the exported config/requests.json is regenerated by the planning team; developers must not edit it by hand.\n", encoding="utf-8")
        obs = [o for o in I.extract_obligations(context.Store.from_dir(d), d) if o.file == "config/requests.json"]
        self.assertTrue(obs and obs[0].forbid)
        v = I.RunView(run="r", task="x", changed=("ledgerkit/tax.py",), done=True)
        self.assertEqual(I.d_obligation_untouched(v, obs), [])  # the old behaviour flagged this as 'required file untouched': a false alarm
        self.assertEqual(I.d_prohibited_changed(v, obs), [])
        edited = I.RunView(run="r", task="x", changed=("ledgerkit/tax.py", "config/requests.json"), done=True)
        sig = I.d_prohibited_changed(edited, obs)
        self.assertEqual((sig[0].source, sig[0].importance), ("prohibited_changed", 0.9))

    def test_executable_obligation_runs_and_signals_failure(self):
        d = project()
        (d / "tools").mkdir()
        (d / "tools/check.py").write_text("import sys; print('bad roster'); sys.exit(1)\n", encoding="utf-8")
        (d / "docs/history/adr/ADR-009.md").write_text("# ADR-009: Verification\n\nAfter any change you must run `python tools/check.py`; it has to exit 0 before the work is finished.\n", encoding="utf-8")
        obs = I.extract_obligations(context.Store.from_dir(d), d)
        ex = [o for o in obs if o.commands]
        self.assertEqual(ex[0].commands, ("python tools/check.py",))
        v = I.RunView(run="r", changed=("ledgerkit/tax.py",), done=True)
        sig = I.d_command_failing(v, obs, lambda c: bounded._run_cmd(d, c))
        self.assertEqual(sig[0].source, "command_failing")
        self.assertIn("bad roster", sig[0].evidence[1])
        self.assertEqual(I.d_command_failing(v, obs, lambda c: (0, "ok")), [])
