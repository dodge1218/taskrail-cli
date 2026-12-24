"""Offline tests for reserved budgets and the delegation policy (no model, no OpenClaw)."""
import os, sys, tempfile, threading, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("TASKRAIL_SRC", os.path.abspath(os.path.join(HERE, "..", "..", "..")))
import dispatch  # noqa: E402


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.b = dispatch.Budget(os.path.join(self.tmp.name, "l.db"), "run", limit_tokens=100_000, headroom_tokens=10_000)

    def tearDown(self):
        self.tmp.cleanup()

    def test_concurrent_admission_never_oversubscribes(self):
        admitted, refused, lock = [], [], threading.Lock()

        def go(i):
            try:
                rid = self.b.admit(f"w{i}", 20_000)       # 30k reserved each -> at most 3 fit in 100k
                with lock:
                    admitted.append(rid)
            except OverflowError:
                with lock:
                    refused.append(i)
        th = [threading.Thread(target=go, args=(i,)) for i in range(20)]
        [t.start() for t in th]
        [t.join() for t in th]
        self.assertEqual(len(admitted), 3)
        self.assertEqual(len(refused), 17)
        self.assertLessEqual(self.b.committed(), 100_000)

    def test_settlement_releases_unused_reservation(self):
        rid = self.b.admit("w", 50_000)                    # 60k reserved
        with self.assertRaises(OverflowError):
            self.b.admit("w2", 40_000)                     # 60k + 50k > 100k
        self.b.settle(rid, 12_000)                         # actual use
        self.assertEqual(self.b.committed(), 12_000)
        self.b.admit("w2", 40_000)                         # now fits: 12k + 50k

    def test_exhaustion_refuses_before_spending(self):
        self.b.settle(self.b.admit("w", 80_000), 85_000)   # a worker overran its cap but stayed inside its reservation
        with self.assertRaises(OverflowError):
            self.b.admit("late", 6_000)                    # 85k + 6k cap + 10k headroom > 100k: refused, nothing started

    def test_double_settle_rejected(self):
        rid = self.b.admit("w", 1000)
        self.b.settle(rid, 500)
        with self.assertRaises(ValueError):
            self.b.settle(rid, 500)

    def test_interrupted_worker_is_settled_with_measured_use(self):
        rid = self.b.admit("w", 30_000)

        class Boom(Exception):
            pass

        def fake_popen(*a, **k):
            raise Boom()
        orig = dispatch.subprocess.Popen
        dispatch.subprocess.Popen = fake_popen
        try:
            with self.assertRaises(Boom):
                dispatch.run_worker(["x"], {}, lambda: 0, 30_000, self.b, rid)
        finally:
            dispatch.subprocess.Popen = orig
        self.assertEqual(self.b.committed(), 0)            # reservation released at the measured use (0 here)

    def test_worker_stopped_at_cap_and_settled(self):
        rid = self.b.admit("w", 1_000)
        ticks = iter(range(0, 10_000_000, 400))
        r = dispatch.run_worker([sys.executable, "-c", "import time; time.sleep(30)"], None, lambda: next(ticks), 1_000,
                                self.b, rid, poll_s=0.05)
        self.assertTrue(r["stopped_at_cap"])
        self.assertLess(r["seconds"], 15)
        self.assertGreaterEqual(self.b.committed(), 1_000)       # settled at measured use, which overshot the cap
        self.assertLessEqual(self.b.committed(), 1_000 + 10_000) # ...but stayed within cap + headroom

    def test_admission_queue_waits_for_capacity(self):
        first = self.b.admit("w1", 60_000)                 # 70k reserved of 100k
        got = {}
        th = threading.Thread(target=lambda: got.setdefault("rid", self.b.admit_wait("w2", 40_000, poll_s=0.05)))
        th.start()
        th.join(0.5)
        self.assertTrue(th.is_alive())                     # 70k + 50k > 100k: queued, not refused
        self.b.settle(first, 20_000)                       # frees capacity
        th.join(5)
        self.assertIn("rid", got)
        self.assertLessEqual(self.b.committed(), 100_000)

    def test_admission_queue_refuses_when_nothing_can_free_capacity(self):
        self.b.settle(self.b.admit("w1", 80_000), 85_000)  # spent, nothing active
        with self.assertRaises(OverflowError):
            self.b.admit_wait("w2", 40_000, poll_s=0.01)

    def test_a_lane_settled_between_the_try_and_the_look_is_not_a_refusal(self):
        first = self.b.admit("w1", 60_000)
        active = self.b.active
        def settles_meanwhile(**kw):
            self.b.active = active
            self.b.settle(first, 10_000)
            return active(**kw)
        self.b.active = settles_meanwhile
        self.assertTrue(self.b.admit_wait("w2", 80_000, poll_s=0.01, max_wait_s=5))

    def test_an_impossible_settlement_keeps_the_reservation(self):
        rid = self.b.admit("w", 50_000)
        held = self.b.outstanding_reserved()
        for bad in (-500_000, float("nan"), float("inf"), None, "5"):
            with self.assertRaises(ValueError):
                self.b.settle(rid, bad)
        self.assertEqual(self.b.outstanding_reserved(), held)
        self.b.settle(rid, 0)

    def test_admission_queue_does_not_wait_for_the_orchestrators_own_allowance(self):
        import tempfile, time
        b = dispatch.Budget(os.path.join(tempfile.mkdtemp(), "l.db"), "r", 1000, 0)
        b.admit("orchestrator", 600)
        t0 = time.time()
        with self.assertRaises(OverflowError):
            b.admit_wait("lane:research", 500, poll_s=0.05, max_wait_s=5)
        self.assertLess(time.time() - t0, 2)

    def test_a_follow_up_turn_in_an_older_session_file_is_counted(self):
        import json, run, tempfile, time
        from unittest import mock
        f = os.path.join(tempfile.mkdtemp(), "rollout-x.jsonl")
        t0 = int(time.time())

        def row(ts, p):
            return json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts)), "payload": p})

        def call(ts, n, total):
            return row(ts, {"type": "token_count", "info": {"total_token_usage": {"total_tokens": total}, "last_token_usage": {"total_tokens": n}}})
        with open(f, "w") as h:
            h.write("\n".join([row(t0 - 60, {"type": "user_message", "message": "x\n[RUNTAG r/all/single0]"}), call(t0 - 50, 100, 100),
                               row(t0, {"type": "user_message", "message": "fix\n[RUNTAG r/all/single1]"}), call(t0 + 1, 30, 130), call(t0 + 2, 40, 170)]))
        with mock.patch.object(run, "rollouts", lambda t: [f]):
            self.assertEqual(run.tagged_usage("RUNTAG r/all/single1", t0 + 0.9), 70)
            self.assertEqual(run.tagged_usage("RUNTAG r/all/single0", t0 - 60), 100)     # also when it is read again after later turns
            self.assertIsNone(run.tagged_usage("RUNTAG r/all/single", t0))                 # no such turn: unknown, not 0
            self.assertIsNone(run.tagged_usage("RUNTAG other/all/single1", t0))

    def rollout(self, *payloads):
        import json, tempfile, time
        f = os.path.join(tempfile.mkdtemp(), "rollout-x.jsonl")
        with open(f, "w") as h:
            for ts, p in payloads:
                h.write(json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts)), "payload": p}) + "\n")
        return f

    def test_turns_of_one_session_add_up_exactly_however_often_they_are_read(self):
        import run
        from unittest import mock
        say = lambda k: {"type": "message", "role": "user", "content": [{"text": f"work\n[RUNTAG r/all/single{k}]"}]}
        call = lambda n, total: {"type": "token_count", "info": {"total_token_usage": {"total_tokens": total}, "last_token_usage": {"total_tokens": n}}}
        f = self.rollout((100, say(0)), (110, call(66972, 66972)), (110, call(66972, 66972)),      # the provider repeats a record
                         (110, say(1)), (120, call(103240, 170212)),                              # starts in the second in which turn 0 ended
                         (130, say(2)), (140, call(44904, 215116)))
        with mock.patch.object(run, "rollouts", lambda t: [f]):
            for _ in range(2):  # the second pass is a restarted reader
                self.assertEqual([run.tagged_usage(f"RUNTAG r/all/single{k}", t) for k, t in enumerate((100, 110.5, 130))], [66972, 103240, 44904])

    def test_an_untagged_turn_is_not_charged_to_the_turn_before(self):
        import run
        from unittest import mock
        call = lambda n, total: {"type": "token_count", "info": {"total_token_usage": {"total_tokens": total}, "last_token_usage": {"total_tokens": n}}}
        say = lambda t: {"type": "message", "role": "user", "content": [{"text": t}]}
        new = {"type": "task_started"}
        plain = self.rollout((100, say("<environment>")), (100, say("[RUNTAG r/a/fix]")), (101, call(5, 5)), (102, say("and now?")), (103, call(7, 12)))
        real = self.rollout((100, new), (100, say("<environment>")), (100, say("[RUNTAG r/a/fix]")), (101, call(3, 3)), (101, say("a message Codex adds inside the turn")), (101, call(2, 5)),
                            (102, new), (102, say("and now?")), (103, call(7, 12)))
        for f in (plain, real):
            with mock.patch.object(run, "rollouts", lambda t: [f]):
                self.assertEqual(run.tagged_usage("RUNTAG r/a/fix", 100), 5)

    def test_a_long_session_does_not_hide_the_tag_of_a_later_turn(self):
        import run
        from unittest import mock
        call = {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 7}, "last_token_usage": {"total_tokens": 7}}}
        f = self.rollout(*[(100, {"type": "user_message", "message": "x" * 7000})] * 80, (100, {"type": "user_message", "message": "[RUNTAG r/a/retry]"}), (101, call))
        with mock.patch.object(run, "rollouts", lambda t: [f]):
            self.assertEqual(run.tagged_usage("RUNTAG r/a/retry", 100), 7)

    def test_a_turn_without_a_readable_count_is_unknown_not_zero(self):
        import run
        from unittest import mock
        say = {"type": "user_message", "message": "[RUNTAG r/a/review]"}
        good = {"type": "token_count", "info": {"total_token_usage": {"total_tokens": 9}, "last_token_usage": {"total_tokens": 9}}}
        for bad in ({}, {"last_token_usage": {"total_tokens": "many"}, "total_token_usage": {"total_tokens": 20}}, {"last_token_usage": {}, "total_token_usage": {"total_tokens": 20}}, "x"):
            f = self.rollout((100, say), (101, good), (102, {"type": "token_count", "info": bad}))
            with mock.patch.object(run, "rollouts", lambda t: [f]):
                self.assertEqual(run.tagged_usage("RUNTAG r/a/review", 100), 9 if bad == {} else None, bad)
        with mock.patch.object(run, "rollouts", lambda t: [self.rollout((100, say))]):
            self.assertIsNone(run.tagged_usage("RUNTAG r/a/review", 100))

    def test_the_receipt_separates_measured_from_unknown_sessions(self):
        import mcp_server, run
        from unittest import mock
        rs = [{"booked": n, "estimated": e, "owned": o} for n, e, o in ((100, False, True), (0, False, False), (260000, True, True), (None, False, True))]
        self.assertEqual(mcp_server.worker_use(rs), (100, 2))
        with mock.patch.object(run, "rollouts", lambda t: []):
            self.assertIsNone(mcp_server.orch_usage(0))

    def test_checks_of_worker_code_get_no_secrets(self):
        import run
        from unittest import mock
        with mock.patch.dict(os.environ, {"TASKRAIL_SEAL_KEY": "k" * 20, "FAKE_API_KEY": "x", "LN_KEEP": "1"}):
            env = run.check_env()
        self.assertEqual({k for k in env if k in ("TASKRAIL_SEAL_KEY", "FAKE_API_KEY", "LN_KEEP")}, {"LN_KEEP"})

    def test_unsettled_reservation_keeps_blocking(self):
        self.b.admit("crashed-dispatcher", 60_000)         # dispatcher died: no settle -> stays reserved (safe direction)
        with self.assertRaises(OverflowError):
            self.b.admit("w", 40_000)


class PolicyTests(unittest.TestCase):
    def test_small_tasks_stay_single(self):
        items = [{"id": f"T{i}", "est_context_tokens": 300, "est_calls": 3, "independent": i < 3} for i in range(5)]
        self.assertEqual(dispatch.plan_delegation(items)["mode"], "single")

    def test_large_independent_lanes_delegate(self):
        items = [{"id": f"L{i}", "est_context_tokens": 12_000, "est_calls": 25, "independent": True} for i in range(6)]
        p = dispatch.plan_delegation(items)
        self.assertEqual(p["mode"], "delegate")
        self.assertTrue(all(d["delegate"] for d in p["items"][:-1]))

    def test_dependent_work_is_not_delegated(self):
        items = [{"id": f"S{i}", "est_context_tokens": 12_000, "est_calls": 25, "independent": False} for i in range(6)]
        self.assertEqual(dispatch.plan_delegation(items)["mode"], "single")


if __name__ == "__main__":
    unittest.main()
