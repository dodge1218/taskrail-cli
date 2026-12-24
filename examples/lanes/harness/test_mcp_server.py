"""Offline protocol test for mcp_server.py (no model, no gateway): initialize, tools/list, plan, unknown tool."""
import json, os, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))


def rpc(lines, env):
    p = subprocess.run([sys.executable, os.path.join(HERE, "mcp_server.py")], input="\n".join(json.dumps(l) for l in lines) + "\n",
                       capture_output=True, text=True, env=env, timeout=60)
    return {m["id"]: m for m in map(json.loads, p.stdout.splitlines())}


class T(unittest.TestCase):
    def setUp(self):
        base = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(base.cleanup)
        self.env = dict(os.environ, LN_BASE=base.name, LN_WORKER_CAP="200000", LN_HEADROOM="60000")

    def test_protocol_and_plan(self):
        out = rpc([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                   {"jsonrpc": "2.0", "method": "notifications/initialized"},
                   {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                   {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "taskrail_plan", "arguments":
                    {"lanes": ["lane3_auth", "lane4_jobs", "lane6_billing"], "budget_tokens": 900000}}},
                   {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "taskrail_plan", "arguments":
                    {"lanes": ["lane3_auth"], "budget_tokens": 300000}}},
                   {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope"}}], self.env)
        self.assertIn("Admission is hard", out[1]["result"]["instructions"])
        self.assertEqual({t["name"] for t in out[2]["result"]["tools"]},
                         {"taskrail_plan", "taskrail_start", "taskrail_status", "taskrail_result", "taskrail_stop"})
        p = json.loads(out[3]["result"]["content"][0]["text"])
        self.assertEqual(p["policy"], "delegate")
        self.assertEqual(p["per_session_reservation"], 260000)
        self.assertEqual(p["sessions_admittable_at_once"], 2)          # (900k - 150k orchestrator) // 260k
        small = json.loads(out[4]["result"]["content"][0]["text"])
        self.assertEqual(small["policy"], "single")
        self.assertIsNotNone(small["warning"])                           # 300k - 150k < one 260k reservation
        self.assertIn("error", out[5])


    def call(self, name, args, rid=9):
        r = rpc([{"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": args}}], self.env)[rid]["result"]
        return r["isError"], r["content"][0]["text"]

    def test_run_id_cannot_reach_the_shell_or_another_folder(self):
        for bad in ("x; touch pwned", "$(touch pwned)", "../x", "a/../b", "", " ", "a" * 65, 5, ["x"]):
            for tool in ("taskrail_start", "taskrail_status", "taskrail_result", "taskrail_stop"):
                if bad == "" and tool == "taskrail_start":
                    continue  # empty means: choose one
                err, text = self.call(tool, {"run_id": bad, "budget_tokens": 900000, "lanes": ["lane3_auth", "lane4_jobs"]})
                self.assertTrue(err, (tool, bad))
                self.assertIn("run_id may contain only", text)

    def test_plan_says_what_the_budget_covers(self):
        lanes = ["lane3_auth", "lane4_jobs", "lane6_billing"]
        p = json.loads(self.call("taskrail_plan", {"lanes": lanes, "budget_tokens": 700000})[1])
        self.assertEqual((p["sessions_admittable_at_once"], p["sessions_needed_at_least"], p["budget_that_covers_them_fully_used"]), (2, 6, 1710000))
        self.assertIn("The budget is 700000 tokens", p["budget_note"])
        self.assertIn("refused", p["budget_note"])
        self.assertIsNone(p["weekly_quota"]["used_percent"])
        self.assertIn("not known", p["weekly_quota"]["note"])

    def test_plan_names_the_weekly_quota_guard_and_start_refuses(self):
        oc = os.path.join(self.env["LN_BASE"], "oc")
        folder = os.path.join(oc, "state", "agents", "a", "agent", "codex-home", "sessions", "x")
        os.makedirs(folder)
        with open(os.path.join(folder, "rollout-1.jsonl"), "w") as f:
            f.write(json.dumps({"timestamp": "2026-01-01T00:00:00Z", "payload": {"type": "token_count", "info": {"last_token_usage": {"total_tokens": 1}, "total_token_usage": {"total_tokens": 1}},
                                "rate_limits": {"primary": {"used_percent": 60.0}}}}) + "\n")
        self.env.update(LN_OC_ROOT=oc, LN_STOP_USED="57")
        a = {"lanes": ["lane3_auth"], "budget_tokens": 2000000, "run_id": f"T-quota-{os.getpid()}"}
        p = json.loads(self.call("taskrail_plan", a)[1])
        self.assertEqual((p["weekly_quota"]["used_percent"], p["weekly_quota"]["stops_at_percent"]), (60.0, 57.0))
        self.assertIn("weekly quota guard: 60%", p["warning"])
        self.assertIn("weekly quota guard", self.call("taskrail_start", a)[1])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(HERE), "runs", a["run_id"] + ".meta.json")))

    def test_a_dead_run_is_reported_as_stopped_and_not_verified(self):
        sys.path.insert(0, HERE)
        import dispatch
        runs = os.path.join(os.path.dirname(HERE), "runs")
        rid = f"T-dead-{os.getpid()}"
        files = [os.path.join(runs, rid + s) for s in (".meta.json", ".ledger.db")]
        os.makedirs(runs, exist_ok=True)
        try:
            b = dispatch.Budget(files[1], rid, 900000, 60000)
            orch = b.admit("orchestrator", 90000)
            with open(files[0], "w") as f:
                json.dump({"run_id": rid, "t0": 0, "budget": 900000, "lanes": ["lane3_auth"], "orch_rid": orch}, f)
            self.env["LN_OC_ROOT"] = os.path.join(self.env["LN_BASE"], "oc")
            os.mkdir(self.env["LN_OC_ROOT"])
            err, text = self.call("taskrail_result", {"run_id": rid})
            r = json.loads(text)
            self.assertEqual((r["done"], r["stopped"], r["verified"], r["still_reserved"]), (False, True, False, 150000))
            self.assertEqual((r["sandboxes_deleted"], r["sandboxes_left"]), ([], {}))   # it started no session
            p = subprocess.run([sys.executable, os.path.join(HERE, "mcp_server.py"), "reconcile", rid], capture_output=True, text=True, env=self.env, timeout=60)
            self.assertEqual(set(json.loads(p.stdout)), {"settled", "sandboxes_deleted", "sandboxes_left"})
        finally:
            for f in os.listdir(runs):
                if f.startswith(rid + "."):
                    os.remove(os.path.join(runs, f))


if __name__ == "__main__":
    unittest.main()
