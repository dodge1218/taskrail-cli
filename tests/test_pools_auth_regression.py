"""Regressions from the Lean benchmark handoff (2026-12-21): usage limits and other tools' MCP sign-in warnings must not
lock a lane out as auth-failed; real auth failures still do; auth-failed lanes are re-probed after AUTH_REPROBE_S."""
import tempfile, time, unittest

from taskrail import pools

MCP_NOISE = ('ERROR rmcp::transport::worker: worker quit with fatal: Transport channel closed, when AuthRequired(AuthRequiredError '
             '{ www_authenticate_header: "Bearer realm=\\"mcp\\", error=\\"invalid_token\\"" })')
LIMIT = "You've hit your usage limit. Upgrade or try again at 4:03 AM."


class AuthRegression(unittest.TestCase):
    def test_limit_plus_mcp_noise_is_limit_not_auth(self):
        text = MCP_NOISE + "\n" + LIMIT
        self.assertTrue(pools.looks_limited(1, text))
        self.assertFalse(pools.looks_auth_failure(1, text))

    def test_mcp_noise_and_failure_is_not_auth(self):
        self.assertFalse(pools.looks_auth_failure(1, MCP_NOISE + "\nsome other error"))

    def test_mcp_noise_exit_zero_no_change(self):
        self.assertFalse(pools.looks_auth_failure(0, MCP_NOISE))
        self.assertFalse(pools.looks_limited(0, MCP_NOISE))

    def test_real_auth_failures_still_detected(self):
        for t in ("Error: not logged in. Run codex login.", "HTTP 401 Unauthorized", "invalid api key provided"):
            self.assertTrue(pools.looks_auth_failure(1, MCP_NOISE + "\n" + t), t)

    def test_task_output_mentioning_401_does_not_park_the_lane(self):
        # Issue #4 item 4: a failing run whose OWN stdout talks about 401/unauthorized (e.g. a test of an auth handler) is a task
        # failure, not a login failure. Only stderr and the last AUTH_TAIL_LINES lines of stdout are considered.
        out = "\n".join(["FAIL test_handler_returns_401_unauthorized", "AssertionError: expected 401"] + [f"line {i}" for i in range(40)])
        self.assertFalse(pools.looks_auth_failure(1, pools.auth_scope("tests failed", out)))
        self.assertTrue(pools.looks_auth_failure(1, out))  # the old whole-output rule would have parked it
        self.assertTrue(pools.looks_auth_failure(1, pools.auth_scope("Error: not logged in", out)))  # a real stderr auth error
        self.assertTrue(pools.looks_auth_failure(1, pools.auth_scope("", out + "\nHTTP 401 Unauthorized")))  # at the end of stdout

    def test_reset_time_parsed(self):
        s = pools.reset_after_s(LIMIT)
        self.assertIsNotNone(s)
        self.assertTrue(0 < s <= 24 * 3600)
        self.assertIsNone(pools.reset_after_s("rate limit"))

    def test_limit_cooldown_uses_reset_time(self):
        with tempfile.TemporaryDirectory() as d:
            pools.mark_limited(d, "codex", "limit", until_s=120)
            st = pools.load(d)
            self.assertAlmostEqual(st["accounts"]["codex"]["cooldownUntil"] - time.time(), 120, delta=5)
            self.assertFalse(pools.auth_failed(st, "codex"))

    def test_auth_failed_lane_is_reprobed_later(self):
        with tempfile.TemporaryDirectory() as d:
            pools.mark_auth_failed(d, "codex", "not logged in")
            st = pools.load(d)
            self.assertTrue(pools.auth_failed(st, "codex"))
            self.assertFalse(pools.auth_failed(st, "codex", at=time.time() + pools.AUTH_REPROBE_S + 1))

    def test_update_under_lock_does_not_deadlock(self):
        # handoff item 3: helpers that log while holding the state lock. _update takes the cross-process lock once per call;
        # nested updates from different calls must complete (no re-entrant acquisition inside one update).
        with tempfile.TemporaryDirectory() as d:
            for _ in range(3):
                pools.mark_used(d, "a"); pools.mark_limited(d, "a", "x"); pools.mark_ok(d, "a")
            self.assertEqual(pools.load(d)["accounts"]["a"]["failures"], 0)


if __name__ == "__main__":
    unittest.main()
