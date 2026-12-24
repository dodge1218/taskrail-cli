"""TaskRail Optimize regression tests: 15 synthetic workflow profiles plus privacy and cache-retention checks. No model calls."""
import json, pathlib, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "taskrail-optimize" / "scripts"))
import assess  # noqa: E402

T0 = 1_790_000_000  # a fixed past time; tests use --period all
SECRET = "SECRET_PROMPT_TEXT_do_not_leak"
PRIVATE_CWD = "C:/private/clientX/repo"


def iso(t):
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


class W:
    """Builds fake runtime logs in a temp dir."""
    def __init__(self, d):
        self.d = pathlib.Path(d)
        self.claude = self.d / "claude"; self.codex = self.d / "codex"; self.oc = self.d / "openclaw"
        for p in (self.claude, self.codex, self.oc):
            p.mkdir()
        self.n = 0

    def claude_session(self, name, calls, sub_of=None):
        """calls: list of dicts(t, ctx, read_frac, out, model, cwd, tools, results, w5, w1h)."""
        proj = self.claude / "proj-a"
        f = (proj / sub_of / "subagents" / f"{name}.jsonl") if sub_of else (proj / f"{name}.jsonl")
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("w", encoding="utf-8") as fh:
            for c in calls:
                self.n += 1
                ctx = c.get("ctx", 20000)
                read = int(ctx * c.get("read_frac", 0.95))
                w = ctx - read - 50
                cc = {"ephemeral_5m_input_tokens": w if c.get("ttl") == "5m" else 0, "ephemeral_1h_input_tokens": w if c.get("ttl", "1h") == "1h" else 0}
                content = [{"type": "text", "text": SECRET}]
                for i, (tn, inp) in enumerate(c.get("tools", [])):
                    content.append({"type": "tool_use", "id": f"tu{self.n}_{i}", "name": tn, "input": inp})
                fh.write(json.dumps({"type": "assistant", "sessionId": name, "timestamp": iso(c["t"]), "cwd": c.get("cwd", PRIVATE_CWD),
                                     "isSidechain": bool(sub_of), "message": {"id": f"m{self.n}", "model": c.get("model", "claude-opus-5-5"),
                                     "content": content, "usage": {"input_tokens": 50, "cache_read_input_tokens": read, "cache_creation_input_tokens": w,
                                                                   "cache_creation": cc, "output_tokens": c.get("out", 400)}}}) + "\n")
                res = c.get("results", [])
                if res:
                    fh.write(json.dumps({"type": "user", "sessionId": name, "timestamp": iso(c["t"] + 1), "message": {"role": "user", "content": [
                        {"type": "tool_result", "tool_use_id": f"tu{self.n}_{i}", "content": "x" * size} for i, size in enumerate(res)]}}) + "\n")

    def ledger(self, rows):
        f = self.d / "ledger.jsonl"
        with f.open("a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps({"kind": "settle", "model": "gpt-5.4-mini", "label": "w/T.md", "ts": iso(r.get("t", T0)), **r}) + "\n")
        return str(f)

    def file(self, name, rows):
        f = self.d / name
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return str(f)

    def run(self, *extra, ledger=None):
        args = ["--claude-dir", str(self.claude), "--codex-dir", str(self.codex), "--openclaw-dir", str(self.oc), "--period", "all", "--no-cache", *extra]
        if ledger:
            args += ["--ledger", ledger]
        a = _parse(args)
        res = assess.assess(a)
        return res, assess.render(res), res["opportunities"]


def _parse(args):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--discover", action="store_true"); ap.add_argument("--period", default="7d")
    for k in ("claude-dir", "codex-dir", "openclaw-dir", "external", "comparison", "prices", "cache-dir", "out", "receipt", "omit"):
        ap.add_argument("--" + k)
    ap.add_argument("--ledger", action="append"); ap.add_argument("--no-cache", action="store_true")
    return ap.parse_args(args)


def keys(ops):
    return [o["key"] for o in ops]


def long_session(n=300, start=100_000, end=350_000, hours=10, cwds=1, **kw):
    return [dict(t=T0 + i * hours * 3600 / n, ctx=int(start + (end - start) * i / n), cwd=f"C:/p{i % cwds}", **kw) for i in range(n)]


class OptimizeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.w = W(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    # 1
    def test_cache_heavy_long_running(self):
        self.w.claude_session("s1", long_session())
        res, txt, ops = self.w.run()
        self.assertEqual(ops[0]["key"], "partition")
        self.assertIn("Cache economics", txt)
        self.assertGreater(res["cache"]["hit_share"], 0.9)

    # 2
    def test_multi_project(self):
        self.w.claude_session("s1", long_session(n=120, hours=4, cwds=5))
        _, _, ops = self.w.run()
        self.assertEqual(ops[0]["key"], "partition")
        self.assertIn("5 directories", ops[0]["evidence"])

    # 3
    def test_subagent_heavy(self):
        self.w.claude_session("p", [dict(t=T0 + i * 60, ctx=30000, tools=[("Task", {"i": i})]) for i in range(30)])
        for j in range(30):
            self.w.claude_session(f"a{j}", [dict(t=T0 + j * 60 + k, ctx=60000) for k in range(8)], sub_of="p")
        res, txt, ops = self.w.run()
        self.assertEqual(ops[0]["key"], "bounded_workers")
        self.assertIn("UNAVAILABLE", ops[0]["evidence"])
        self.assertIn("C. unmanaged workers", txt)

    # 4
    def test_worker_failures_not_invented_and_verified_when_measured(self):
        self.w.claude_session("p", [dict(t=T0 + i * 60, ctx=30000, tools=[("Task", {"i": i})]) for i in range(12)])
        _, txt, ops = self.w.run()
        self.assertNotRegex(txt, r"failure rate \d")
        comp = self.w.file("comp.jsonl", [{"task": f"t{i}", "arm": "native", "success": i % 2 == 0, "usd": 0.05} for i in range(10)] +
                           [{"task": f"t{i}", "arm": "taskrail", "success": True, "usd": 0.04} for i in range(10)])
        _, _, ops = self.w.run("--comparison", comp)
        v = [o for o in ops if o["status"] == "VERIFIED"]
        self.assertEqual(len(v), 1)
        self.assertIn("taskrail costs less", v[0]["title"])

    # 5
    def test_external_api_heavy(self):
        rows = []
        for i in range(20):
            rows += [{"ts": iso(T0 + i * 1000 + k), "provider": "higgsfield", "kind": "video", "cost_usd": 0.5, "status": "failed", "request_hash": f"r{i}"} for k in range(3)]
            rows.append({"ts": iso(T0 + i * 1000 + 10), "provider": "higgsfield", "kind": "video", "cost_usd": 0.5, "status": "ok", "request_hash": f"r{i}"})
        ext = self.w.file("ext.jsonl", rows)
        res, txt, ops = self.w.run("--external", ext)
        self.assertEqual(ops[0]["key"], "external_dedup")
        self.assertIn("20 retry storms", ops[0]["evidence"])
        self.assertAlmostEqual(ops[0]["addressable_usd"], 30.0)

    # 6
    def test_tool_output_heavy(self):
        self.w.claude_session("s", [dict(t=T0 + i * 30, ctx=60000 + i * 200, results=[80_000] if i % 3 == 0 else [], tools=[("Bash", {"c": i})]) for i in range(60)])
        _, _, ops = self.w.run()
        self.assertIn("tool_compression", keys(ops))

    # 7
    def test_formal_verification_review_spend(self):
        led = self.w.ledger([{"in": 40000, "cached": 30000, "out": 2000, "label": "lean/rev.check", "usd": 0.02} for _ in range(30)] +
                            [{"in": 40000, "cached": 30000, "out": 2000} for _ in range(30)])
        res, txt, ops = self.w.run(ledger=led)
        self.assertIn("deterministic_checks", keys(ops))
        self.assertEqual(res["roles"]["review"][0], 30)

    # 8
    def test_long_running_researcher(self):
        self.w.claude_session("s", long_session(n=200, start=150_000, end=220_000, hours=30))
        _, _, ops = self.w.run()
        self.assertEqual(ops[0]["key"], "partition")

    # 9
    def test_expensive_model_overuse(self):
        self.w.claude_session("s", [dict(t=T0 + i * 120, ctx=15000, out=80, model="claude-fable-5-2") for i in range(80)])
        _, _, ops = self.w.run()
        m = [o for o in ops if o["key"] == "model_match"]
        self.assertTrue(m)
        self.assertEqual(m[0]["status"], "HYPOTHESIZED")

    # 10
    def test_efficient_user(self):
        self.w.claude_session("s", [dict(t=T0 + i * 60, ctx=12000, model="claude-sonnet-5-5") for i in range(10)])
        _, txt, ops = self.w.run()
        self.assertEqual(ops, [])
        self.assertIn("TaskRail is not needed", txt)

    # 11
    def test_missing_records(self):
        res, txt, ops = self.w.run()
        self.assertIn("No usage records were found", txt)
        self.assertEqual(res["coverage"]["taskrail ledger"], "unavailable")
        self.assertIn("unavailable", res["coverage"]["external APIs"])

    # 12
    def test_incomplete_cache_accounting_and_unknown_model(self):
        f = self.w.oc / "main" / "sessions"; f.mkdir(parents=True)
        (f / "s.jsonl").write_text("\n".join(json.dumps({"type": "message", "timestamp": iso(T0 + i), "message": {"role": "assistant", "model": "mystery-model-9",
                                   "usage": {"input": 1000, "output": 100}}}) for i in range(5)) + "\n", encoding="utf-8")
        res, txt, _ = self.w.run()
        self.assertEqual(res["unpriced_calls"], 5)
        self.assertEqual(res["usd"]["total"], 0)
        self.assertIn("no known price", txt)
        self.assertNotIn("mystery-model-9", txt)  # an unknown name could be private: a hash, unless --raw
        self.assertRegex(txt, r"models: name-[0-9a-f]{10}; add prices with --prices, see full names with --raw")

    # 13
    def test_mixed_managed_and_unmanaged(self):
        led = self.w.ledger([{"in": 10000, "cached": 5000, "out": 500} for _ in range(7)])
        self.w.claude_session("p", [dict(t=T0 + i, ctx=20000) for i in range(3)])
        self.w.claude_session("a", [dict(t=T0 + 10 + i, ctx=20000) for i in range(4)], sub_of="p")
        res, txt, _ = self.w.run(ledger=led)
        self.assertEqual(res["roles"]["managed_worker"][0], 7)
        self.assertEqual(res["roles"]["unmanaged_worker"][0], 4)
        self.assertEqual(res["roles"]["parent"][0], 3)
        self.assertIn("B. TaskRail-managed workers | 7", txt)

    # 14
    def test_creative_repeats_not_waste(self):
        rows = [{"ts": iso(T0 + i * 30), "provider": "imgapi", "kind": "image", "cost_usd": 0.2, "status": "ok", "request": "a red fox"} for i in range(20)]
        ext = self.w.file("ext.jsonl", rows)
        _, _, ops = self.w.run("--external", ext)
        e = [o for o in ops if o["key"] == "external_dedup"]
        self.assertTrue(e)
        self.assertEqual(e[0]["addressable_usd"], 0)
        self.assertIn("NOT counted as waste", e[0]["evidence"])

    # 15
    def test_native_already_cheaper(self):
        comp = self.w.file("comp.jsonl", [{"task": f"t{i}", "arm": "native", "success": True, "usd": 0.02} for i in range(10)] +
                           [{"task": f"t{i}", "arm": "taskrail", "success": True, "usd": 0.05} for i in range(10)])
        _, txt, ops = self.w.run("--comparison", comp)
        self.assertEqual(ops[0]["key"], "native")
        self.assertIn("native costs less", ops[0]["title"])
        self.assertIn("Keep native execution", txt)

    # privacy and safety
    def test_no_content_or_paths_leak(self):
        self.w.claude_session("s1", long_session())
        res, txt, _ = self.w.run()
        rec = json.dumps(assess.receipt(res))
        for blob in (txt, rec, json.dumps(res, default=str)):
            self.assertNotIn(SECRET, blob)
            self.assertNotIn("clientX", blob)
            self.assertNotIn(str(self.w.d), blob.replace("\\\\", "\\")) if blob is not txt else None
        self.assertNotIn(self.tmp.name, txt)

    def test_ttl_replay_recommends_1h_for_idle_gaps(self):
        calls = []
        t = T0
        for i in range(60):
            t += 900 if i % 2 else 30  # alternating 15-minute gaps
            calls.append(dict(t=t, ctx=200_000, ttl="5m", read_frac=0.0 if i % 2 else 0.97))
        self.w.claude_session("s", calls)
        res, _, ops = self.w.run()
        self.assertGreater(res["cache"]["rebuilds"], 20)
        c = [o for o in ops if o["key"] == "cache_ttl"]
        self.assertTrue(c)
        self.assertIn("1-hour", c[0]["title"])

    def test_cache_reuse_on_rerun(self):
        self.w.claude_session("s", [dict(t=T0 + i, ctx=10000) for i in range(5)])
        a = _parse(["--claude-dir", str(self.w.claude), "--period", "all", "--cache-dir", str(self.w.d / "c")])
        assess.assess(a)
        r2 = assess.assess(a)
        self.assertEqual(r2["overhead"]["files_parsed"], 0)
        self.assertEqual(r2["overhead"]["files_from_cache"], 1)



class McpNameHashing(unittest.TestCase):
    def test_mcp_tool_names_hashed(self):
        self.assertTrue(assess.tool_name("mcp__claude_ai_Gmail__send_message").startswith("mcp:"))
        self.assertNotIn("Gmail", assess.tool_name("mcp__claude_ai_Gmail__send_message"))
        self.assertEqual(assess.tool_name("Bash"), "Bash")

if __name__ == "__main__":
    unittest.main()
