"""Audit tests: synthetic transcripts with known answers, dedup, sanitization, read-only, no network."""
import json
import socket
import tempfile
import unittest
from pathlib import Path

from taskrail import audit

SECRET = "sk-FAKESECRET1234567890"
EMAIL = "someone@example.com"
PATHLIKE = "C:/Users/someone/private-project"


def _asst(mid, t, fresh, wr, rd, out, tools=(), model="claude-sonnet-5-5", rid=None):
    return {"type": "assistant", "timestamp": t, "requestId": rid or "r" + mid,
            "message": {"id": mid, "model": model, "role": "assistant",
                        "content": list(tools), "usage": {"input_tokens": fresh, "cache_creation_input_tokens": wr,
                                                           "cache_read_input_tokens": rd, "output_tokens": out}}}


def _use(uid, cmd, name="Bash"):
    return {"type": "tool_use", "id": uid, "name": name, "input": {"command": cmd, "description": "x"}}


def _res(uid, text, t):
    return {"type": "user", "timestamp": t, "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": uid, "content": text}]}}


def write(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf8")


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def claude_session(self):
        big = "x" * 40000                      # 10k est tokens
        rows = [
            _asst("m1", "2026-12-01T00:00:00Z", 10, 20000, 0, 100, [_use("u1", f"cat {PATHLIKE}/f.txt; echo {SECRET} {EMAIL}")]),
            _res("u1", big, "2026-12-01T00:00:02Z"),
            # duplicate streamed record of m1 (same id/request) must not double count
            _asst("m1", "2026-12-01T00:00:03Z", 10, 20000, 0, 100),
            _asst("m2", "2026-12-01T00:00:10Z", 10, 100, 30000, 50, [_use("u2", f"cat {PATHLIKE}/f.txt; echo {SECRET} {EMAIL}")]),
            _res("u2", big, "2026-12-01T00:00:12Z"),                  # identical result -> redundant
            _asst("m3", "2026-12-01T00:00:20Z", 10, 100, 40000, 50, [_use("u3", "git commit -m x")]),
            _res("u3", "ok", "2026-12-01T00:00:22Z"),
            # early invalidation: prefix lost within TTL
            _asst("m4", "2026-12-01T00:00:30Z", 10, 45000, 0, 50),
            # idle gap > TTL then rebuild
            _asst("m5", "2026-12-01T00:20:30Z", 10, 45000, 0, 50),
        ]
        write(self.root / "proj" / "sess1.jsonl", rows)
        return self.root / "proj"

    def test_dedup_and_totals(self):
        d = self.claude_session()
        res = audit.run_audit([str(d)], [], audit.load_prices(None))
        o = res["overall"]
        self.assertEqual(o["scope"]["calls_after_dedup"], 5)
        self.assertEqual(o["scope"]["duplicate_records_within_files"], 1)
        self.assertEqual(o["tokens"]["output"], 100 + 50 * 4)
        self.assertEqual(o["tokens"]["cache_write"], 20000 + 100 + 100 + 45000 + 45000)
        self.assertEqual(o["work_proxies"]["commits"], 1)

    def test_cache_causes_split(self):
        o = audit.run_audit([str(self.claude_session())], [], audit.load_prices(None))["overall"]
        self.assertEqual(o["cache"]["early_invalidation_events"], 1)
        self.assertEqual(o["cache"]["ttl_gap_events"], 1)
        self.assertGreater(o["ttl_gap_rebuild"]["usd"], 0)

    def test_redundant_and_oversized_detected(self):
        o = audit.run_audit([str(self.claude_session())], [], audit.load_prices(None))["overall"]
        names = {r["name"]: r for r in o["opportunities_ranked"]}
        self.assertEqual(names["redundant_unchanged_calls"]["events"], 1)
        self.assertEqual(names["oversized_results_capped_2k"]["events"], 2)
        self.assertEqual(names["oversized_results_capped_2k"]["usd"] > 0, True)

    def test_cross_file_dedup(self):
        d = self.claude_session()
        (d / "sess1_resumed.jsonl").write_text((d / "sess1.jsonl").read_text(encoding="utf8"), encoding="utf8")
        o = audit.run_audit([str(d)], [], audit.load_prices(None))["overall"]
        self.assertEqual(o["scope"]["calls_after_dedup"], 5)
        self.assertEqual(o["scope"]["duplicate_calls_across_files"], 5)

    def test_report_is_sanitized(self):
        d = self.claude_session()
        res = audit.run_audit([str(d)], ["secret=" + SECRET], audit.load_prices(None))
        text = audit.render_md(res, "unknown", None) + json.dumps(res)
        for needle in (SECRET, EMAIL, "someone", "private-project", "Users", "-m x", "x" * 50):
            self.assertNotIn(needle, text)
        self.assertIn("secret", res["by_tag"])      # the tag name is reported, never its text

    def test_unsafe_tool_names_are_masked(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 1, 1, 1, 1, [_use("u1", "ls", name=f"mcp__{EMAIL}__tool")])]
        write(self.root / "p" / "s.jsonl", rows)
        res = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))
        self.assertNotIn(EMAIL, json.dumps(res))

    def test_originals_untouched_and_no_network(self):
        d = self.claude_session()
        f = d / "sess1.jsonl"
        before = (f.read_bytes(), f.stat().st_mtime_ns)
        orig = socket.socket
        socket.socket = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used"))
        try:
            audit.main([str(d), "--out", str(self.root / "out")])
        finally:
            socket.socket = orig
        self.assertEqual(before, (f.read_bytes(), f.stat().st_mtime_ns))
        self.assertTrue((self.root / "out" / "audit.md").exists())
        self.assertTrue((self.root / "out" / "audit.json").exists())

    def test_cache_dir_gives_same_result(self):
        d = self.claude_session()
        a = audit.run_audit([str(d)], [], audit.load_prices(None), cache_dir=str(self.root / "c"))
        b = audit.run_audit([str(d)], [], audit.load_prices(None), cache_dir=str(self.root / "c"))
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        self.assertTrue(list((self.root / "c").glob("*.json")))

    def test_subagent_files_are_marked(self):
        d = self.claude_session()
        write(d / "sess1" / "subagents" / "agent-a.jsonl",
              [_asst("s1", "2026-12-01T00:01:00Z", 5, 30000, 0, 20, [_use("a1", "cat f")]), _res("a1", "y" * 100, "2026-12-01T00:01:02Z")])
        o = audit.run_audit([str(d)], [], audit.load_prices(None))["overall"]
        self.assertEqual(o["subagents"]["files"], 1)
        self.assertEqual(o["scope"]["sessions"], 1)

    def test_codex_usage_source_not_double_counted(self):
        rows = [{"type": "session_meta", "ordinal": 0, "timestamp": "2026-12-01T00:00:00Z", "payload": {"id": "s"}},
                {"type": "turn_context", "timestamp": "2026-12-01T00:00:01Z", "payload": {"model": "gpt-x"}}]
        for i in range(3):
            u = {"input_tokens": 1000 * (i + 1), "cached_input_tokens": 500 * i, "cache_write_input_tokens": 0, "output_tokens": 10, "total_tokens": 1000 * (i + 1) + 10}
            rows.append({"type": "token_usage_record", "timestamp": f"2026-12-01T00:00:0{i+2}Z", "payload": {"response_id": f"r{i}", "usage": u}})
            rows.append({"type": "event_msg", "timestamp": f"2026-12-01T00:00:0{i+2}Z", "payload": {"type": "token_count", "info": {"last_token_usage": u, "total_token_usage": u}}})
        write(self.root / "cx" / "rollout-1.jsonl", rows)
        prices = {"gpt-x": {"in": 1, "out": 2, "cache_read": 0.1, "cache_write": 1}}
        o = audit.run_audit([str(self.root / "cx")], [], prices)["overall"]
        self.assertEqual(o["scope"]["calls_after_dedup"], 3)
        self.assertEqual(o["tokens"]["output"], 30)
        self.assertEqual(o["tokens"]["cache_read"], 0 + 500 + 1000)

    def test_unpriced_model_is_not_guessed(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 100, 0, 0, 10, model="mystery-model")]
        write(self.root / "p" / "s.jsonl", rows)
        o = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]
        self.assertEqual(o["api_equivalent_usd"], 0)
        self.assertEqual(o["unpriced_tokens_by_model"], {"mystery-model": 110})

    def test_spend_log_counts_settle_rows_only(self):
        p = self.root / "ledger.jsonl"
        p.write_text("\n".join([json.dumps({"kind": "reservation", "usd": 5, "account": "paid"}),
                                json.dumps({"kind": "settle", "usd": 0.5, "account": "paid"}),
                                json.dumps({"kind": "settle", "usd": 1.0, "account": "free"}), "{bad"]), encoding="utf8")
        s = audit.spend_log_summary(str(p))
        self.assertEqual((s["cash_usd"], s["free_allocation_list_usd"], s["unparseable_lines"]), (0.5, 1.0, 1))


    def test_decision_reuse_headroom_is_a_ceiling_with_known_counts(self):
        def res(uid, t, err=False):
            r = _res(uid, "ok", t)
            r["message"]["content"][0]["is_error"] = err
            return r
        txt = {"type": "text", "text": "thinking out loud"}
        rows = [
            _asst("a1", "2026-12-01T00:00:00Z", 1, 100, 0, 10, [_use("v1", "make")]), res("v1", "2026-12-01T00:00:01Z"),
            _asst("a2", "2026-12-01T00:00:02Z", 1, 0, 100, 10, [_use("v2", "make test")]), res("v2", "2026-12-01T00:00:03Z"),      # candidate, shell
            _asst("a3", "2026-12-01T00:00:04Z", 1, 0, 110, 10, [txt, _use("v3", "ls")]), res("v3", "2026-12-01T00:00:05Z"),         # has text
            _asst("a4", "2026-12-01T00:00:06Z", 1, 0, 120, 10, [_use("v4", "make")]), res("v4", "2026-12-01T00:00:07Z", err=True),  # candidate, shell
            _asst("a5", "2026-12-01T00:00:08Z", 1, 0, 130, 10, [_use("v5", "make")]), res("v5", "2026-12-01T00:00:09Z"),            # prev errored
            _asst("a6", "2026-12-01T00:00:10Z", 1, 0, 140, 10, [_use("v6", "x", name="Read")]), res("v6", "2026-12-01T00:00:11Z"),   # candidate, not shell
            _asst("a7", "2026-12-01T00:00:12Z", 1, 0, 150, 10, [_use("v7", "y", name="Read")]), res("v7", "2026-12-01T00:00:13Z"),   # candidate, chain of 2
        ]
        write(self.root / "r" / "s.jsonl", rows)
        dr = audit.run_audit([str(self.root / "r")], [], audit.load_prices(None))["overall"]["decision_reuse_headroom"]
        self.assertEqual(dr["tool_requests"], 7)
        self.assertEqual(dr["tool_only_after_clean_result"]["requests"], 4)
        self.assertEqual(dr["shell_chain_after_clean_exit"]["requests"], 2)
        self.assertEqual(dr["chains_of_2plus"], 1)
        self.assertEqual(dr["requests_in_chains"], 1)
        self.assertIn("CEILING", dr["scope"])
        self.assertNotIn("make test", json.dumps(dr))

    def test_motifs_use_allowlisted_shapes_and_hashes_only(self):
        def ses(name):
            rows = []
            for k, cmd in enumerate(["git status", "python -m unittest -q", "secretprog --token abc123", "git status"]):
                t = f"2026-12-01T00:00:{k * 4:02d}Z"
                t2 = f"2026-12-01T00:00:{k * 4 + 2:02d}Z"
                rows += [_asst(f"{name}{k}", t, 1, 0, 100 + k, 10, [_use(f"{name}u{k}", cmd)]), _res(f"{name}u{k}", t2 and "ok", t2)]
            rows.append(_asst(f"{name}z", "2026-12-01T00:01:00Z", 1, 0, 200, 10, [_use(f"{name}uz", "git status")]))
            write(self.root / "m" / f"{name}.jsonl", rows)
        ses("s1"); ses("s2")
        res = audit.run_audit([str(self.root / "m")], [], audit.load_prices(None))
        m = res["overall"]["decision_reuse_headroom"]["motifs"]
        self.assertGreaterEqual(m["candidates"], 6)
        self.assertGreater(m["literal_pair_recurs_in_2plus_sessions"]["requests"], 0)
        blob = json.dumps(res)
        self.assertNotIn("secretprog", blob)
        self.assertNotIn("abc123", blob)
        self.assertIn("python -m unittest", blob)
        self.assertEqual(audit._shape("secretprog --x"), "other")

class AuditRobustness(unittest.TestCase):
    """Independent review item 3: valid-but-unexpected JSON, oversized records and hostile model strings must not abort or leak."""

    def test_unexpected_shapes_do_not_abort_and_hostile_model_names_are_not_reported(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            hostile = "gpt-secret-project-name with spaces/and\nnewlines " + "x" * 200
            rows = [
                [1, 2, 3],                                                           # valid JSON, wrong shape
                {"type": "assistant", "timestamp": "2026-12-01T00:00:00Z", "message": {"id": "a", "model": hostile, "usage": {"input_tokens": "lots", "output_tokens": {"n": 1}}, "content": "text"}},
                {"type": "assistant", "timestamp": "2026-12-01T00:00:01Z", "message": {"id": "b", "model": ["list"], "usage": {"input_tokens": 10**30, "output_tokens": -5}}},
                _asst("ok", "2026-12-01T00:00:02Z", 5, 0, 100, 7),
            ]
            write(root / "p" / "s.jsonl", rows)
            res = audit.run_audit([str(root / "p")], [], audit.load_prices(None))
            self.assertEqual(res["overall"]["scope"]["calls_after_dedup"], 3)  # the odd records were tolerated, not fatal
            blob = json.dumps(res)
            self.assertNotIn("secret-project", blob)
            self.assertNotIn("spaces", blob)

    def test_oversized_record_is_skipped(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            (root / "p").mkdir()
            big = '{"type":"assistant","message":{"id":"x","pad":"' + "a" * (audit.MAX_LINE_BYTES + 10) + '"}}\n'
            (root / "p" / "s.jsonl").write_text(big + json.dumps(_asst("ok", "2026-12-01T00:00:02Z", 5, 0, 100, 7)) + "\n", encoding="utf8")
            res = audit.run_audit([str(root / "p")], [], audit.load_prices(None))
            self.assertEqual(res["overall"]["scope"]["calls_after_dedup"], 1)  # the 8 MB record was skipped, the normal one counted


if __name__ == "__main__":
    unittest.main()


class AuditRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_repeat_after_compaction_is_not_redundant(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 10, 60000, 0, 10, [_use("u1", "cat f")]), _res("u1", "same", "2026-12-01T00:00:01Z"),
                _asst("m2", "2026-12-01T00:00:05Z", 10, 100, 60000, 10),
                # context collapses (compaction), then the same read is legitimately repeated
                _asst("m3", "2026-12-01T00:00:10Z", 10, 9000, 0, 10, [_use("u2", "cat f")]), _res("u2", "same", "2026-12-01T00:00:11Z"),
                _asst("m4", "2026-12-01T00:00:15Z", 10, 50, 9000, 10)]
        write(self.root / "p" / "s.jsonl", rows)
        o = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]
        self.assertEqual(o["context"]["compactions_or_resets"], 1)
        names = {r["name"] for r in o["opportunities_ranked"]}
        self.assertNotIn("redundant_unchanged_calls", names)

    def test_changed_result_is_polling_not_redundant(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 10, 1000, 0, 10, [_use("u1", "tail log")]), _res("u1", "line1", "2026-12-01T00:00:01Z"),
                _asst("m2", "2026-12-01T00:00:05Z", 10, 10, 1000, 10, [_use("u2", "tail log")]), _res("u2", "line1\nline2", "2026-12-01T00:00:06Z"),
                _asst("m3", "2026-12-01T00:00:10Z", 10, 10, 1010, 10)]
        write(self.root / "p" / "s.jsonl", rows)
        o = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]
        self.assertNotIn("redundant_unchanged_calls", {r["name"] for r in o["opportunities_ranked"]})

    def test_cross_agent_repeat_counts_even_after_parent_context(self):
        main = [_asst("m1", "2026-12-01T00:00:00Z", 10, 1000, 0, 10, [_use("u1", "cat f")]), _res("u1", "same", "2026-12-01T00:00:01Z"),
                _asst("m2", "2026-12-01T00:00:05Z", 10, 10, 1000, 10)]
        sub = [_asst("s1", "2026-12-01T00:00:10Z", 10, 1000, 0, 10, [_use("a1", "cat f")]), _res("a1", "same", "2026-12-01T00:00:11Z"),
               _asst("s2", "2026-12-01T00:00:15Z", 10, 10, 1000, 10)]
        write(self.root / "p" / "s.jsonl", main)
        write(self.root / "p" / "s" / "subagents" / "a.jsonl", sub)
        o = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]
        self.assertEqual(o["subagents"]["cross_dup"], 1)

    def test_unpriced_events_still_counted_in_tokens(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 10, 1000, 0, 10, [_use("u1", "cat f")], model="mystery"), _res("u1", "z" * 40000, "2026-12-01T00:00:01Z"),
                _asst("m2", "2026-12-01T00:00:05Z", 10, 10, 11000, 10, model="mystery")]
        write(self.root / "p" / "s.jsonl", rows)
        o = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]
        r = {x["name"]: x for x in o["opportunities_ranked"]}["oversized_results_capped_2k"]
        self.assertGreater(r["tokens"], 0)
        self.assertEqual(r.get("usd", 0), 0)
        self.assertEqual(r["unpriced_events"], 1)

    def test_tag_propagates_to_whole_session_and_ors_needles(self):
        main = [_asst("m1", "2026-12-01T00:00:00Z", 1, 1, 1, 1), {"type": "user", "timestamp": "2026-12-01T00:00:01Z", "cwd": "marker-A", "message": {"role": "user", "content": "x"}}]
        sub = [_asst("s1", "2026-12-01T00:00:10Z", 2, 2, 2, 2)]
        write(self.root / "p" / "s.jsonl", main)
        write(self.root / "p" / "s" / "subagents" / "a.jsonl", sub)
        res = audit.run_audit([str(self.root / "p")], ["t=marker-B", "t=marker-A"], audit.load_prices(None))
        self.assertEqual(res["by_tag"]["t"]["scope"]["calls_after_dedup"], 2)     # subagent file inherits the session tag

    def test_one_hour_ttl_is_read_from_usage_records(self):
        def a(mid, t, wr, rd, w1):
            r = _asst(mid, t, 10, wr, rd, 10)
            r["message"]["usage"]["cache_creation"] = {"ephemeral_1h_input_tokens": w1, "ephemeral_5m_input_tokens": wr - w1}
            return r
        rows = [a("m1", "2026-12-01T00:00:00Z", 30000, 0, 30000),
                a("m2", "2026-12-01T00:00:10Z", 10, 30000, 0),
                a("m3", "2026-12-01T00:20:10Z", 30000, 0, 30000),      # 20 min later: inside a 1h TTL, so the prefix was lost early
                a("m4", "2026-12-01T00:20:20Z", 10, 30000, 0),
                a("m5", "2026-12-01T02:30:20Z", 30000, 0, 30000)]      # 2h later: expiry is expected
        write(self.root / "p" / "s.jsonl", rows)
        c = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]["cache"]
        self.assertEqual(c["early_invalidation_events"], 1)
        self.assertEqual(c["ttl_gap_events"], 1)
        self.assertGreater(c["write_tokens_under_1h_ttl_files"], 0)


class AuditSanitizeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_mcp_tool_names_collapse(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 1, 1, 1, 1, [_use("u1", "x", name="mcp__claude_ai_Gmail__search_threads")]),
                _res("u1", "r", "2026-12-01T00:00:01Z")]
        write(self.root / "p" / "s.jsonl", rows)
        text = json.dumps(audit.run_audit([str(self.root / "p")], [], audit.load_prices(None)))
        self.assertNotIn("Gmail", text)
        self.assertIn("mcp_tool", text)

    def test_anonymize_models_relabels_unpriced_only(self):
        rows = [_asst("m1", "2026-12-01T00:00:00Z", 10, 0, 0, 1, model="secret-preview-model"),
                _asst("m2", "2026-12-01T00:00:05Z", 10, 0, 0, 1, model="claude-sonnet-5-5")]
        write(self.root / "p" / "s.jsonl", rows)
        prices = audit.load_prices(None)
        res = audit.anonymize_models(audit.run_audit([str(self.root / "p")], [], prices), prices)
        text = json.dumps(res)
        self.assertNotIn("secret-preview-model", text)
        self.assertIn("unpriced-model-1", text)
        self.assertIn("claude-sonnet-5-5", text)

    def test_cost_by_role_and_model(self):
        write(self.root / "p" / "s.jsonl", [_asst("m1", "2026-12-01T00:00:00Z", 1000, 0, 0, 100, model="claude-opus-5-5")])
        write(self.root / "p" / "s" / "subagents" / "a.jsonl", [_asst("s1", "2026-12-01T00:00:10Z", 1000, 0, 0, 100, model="claude-sonnet-5-5")])
        o = audit.run_audit([str(self.root / "p")], [], audit.load_prices(None))["overall"]
        rows = {(r["role"], r["model"]): r for r in o["by_role_model"]}
        self.assertEqual(set(rows), {("main", "claude-opus-5-5"), ("subagent", "claude-sonnet-5-5")})
        self.assertGreater(rows[("main", "claude-opus-5-5")]["api_equivalent_usd"], rows[("subagent", "claude-sonnet-5-5")]["api_equivalent_usd"])
        self.assertEqual(o["subagents"]["tokens"], 1100)
