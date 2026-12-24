"""`taskrail resources ingest --rebuild` corrects history without losing any of it: every token once, twice the same, safe to interrupt."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from taskrail import resources as R


def lines(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def claude(mid, i, o, cr, w5, w1h):
    return {"type": "assistant", "timestamp": "2026-12-20T10:00:00Z", "message": {"id": mid, "model": "claude-opus-5-5", "usage": {
        "input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": w5 + w1h,
        "cache_creation": {"ephemeral_5m_input_tokens": w5, "ephemeral_1h_input_tokens": w1h}}}}


def codex(session, calls):
    """calls: (input including cached, cached, output) per model call; every cumulative total is reported twice, as the client does."""
    rows, total = [{"type": "session_meta", "payload": {"id": session}}], [0, 0, 0]
    for c in calls:
        total = [a + b for a, b in zip(total, c)]
        u = [{"input_tokens": i, "cached_input_tokens": k, "output_tokens": o, "total_tokens": i + o} for i, k, o in (total, c)]
        rows += [{"type": "event_msg", "timestamp": "2026-12-20T10:00:00Z", "payload": {"type": "token_count", "info": {"total_token_usage": u[0], "last_token_usage": u[1]}}}] * 2
    return rows


class Rebuild(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.home = self.d / "home"
        self.store = self.home / "resources.jsonl"
        self.ledger = self.d / "spend.jsonl"
        lines(self.d / "claude" / "p" / "s1.jsonl", [claude("m1", 3, 20, 100, 40, 60), claude("m1", 3, 20, 100, 40, 60), claude("m2", 1, 5, 200, 0, 0)])
        lines(self.d / "claude" / "p" / "s2.jsonl", [claude("m1", 3, 20, 100, 40, 60)])  # a resumed session replays earlier messages
        lines(self.d / "codex" / "a.jsonl", codex("S-a", [(1000, 800, 10), (1200, 1000, 20)]))
        lines(self.d / "codex" / "b.jsonl", codex("S-b", [(500, 0, 7)]))
        self.settle = {"kind": "settle", "id": "r1", "ts": "2026-12-20T00:00:00Z", "account": "paid", "model": "m", "in": 1000, "cached": 600, "cache_write": 300, "out": 50, "usd": 0.5}
        lines(self.ledger, [self.settle])
        lines(self.home / "resources.json", [{"accounts": {"paid": {"mechanism": "metered"}}, "sources": {
            "claude": str(self.d / "claude"), "codex": str(self.d / "codex"), "ledgers": [str(self.ledger)]}}])

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(R.main(["--home", str(self.home), "ingest", *args]), 0)
        return out.getvalue()

    def rows(self):
        return [r for r in map(json.loads, self.store.read_text(encoding="utf-8").splitlines()) if r["kind"] != "reconcile"]

    def totals(self):
        return R.summarize(self.home, window=None)["total"]["tokens"]

    EXPECTED = {"in": 4 + 900 + 100, "cr": 300 + 1800 + 600, "cw": 100 + 300, "out": 25 + 37 + 50}

    def test_every_token_once_and_repeating_changes_nothing(self):
        for args in ([], [], ["--rebuild"], ["--rebuild"]):
            self.run_cli(*args)
            self.assertEqual(self.totals(), self.EXPECTED)
            self.assertEqual(len({r["eid"] for r in self.rows()}), len(self.rows()))
        self.assertEqual(len(list(self.home.glob("*.bak-*"))), 2)  # also when both rebuilds happen within one second
        self.assertEqual(list(self.home.glob("*rebuild-*")) + list(self.home.glob("*.new-*")), [])

    def test_rebuild_corrects_a_row_imported_with_the_old_split(self):
        self.run_cli()
        old = [{**r, "tokens": {**r["tokens"], "in": 400}} if r["source"] == "router_ledger" else r for r in self.rows()]
        lines(self.store, old)
        self.run_cli("--rebuild")
        self.assertEqual(self.totals(), self.EXPECTED)
        self.assertFalse(any(r.get("source_missing") for r in self.rows()))

    def test_records_whose_source_is_gone_are_kept_and_marked(self):
        self.run_cli()
        (self.d / "codex" / "a.jsonl").rename(self.d / "codex" / "a.jsonl.zst")
        for _ in range(2):
            out = self.run_cli("--rebuild")
            self.assertIn('"source_missing": 2', out)
            self.assertIn("1 compressed session file(s)", out)
            self.assertEqual(self.totals(), self.EXPECTED)
        self.assertEqual({r["session"] for r in self.rows() if r.get("source_missing")}, {"S-a"})
        rep = R.summarize(self.home, window=None)
        self.assertEqual(rep["audit"]["source_missing"], 2)
        self.assertTrue(any("not corrected" in x for x in rep["quality"]["reasons"]))
        (self.d / "codex" / "a.jsonl.zst").rename(self.d / "codex" / "a.jsonl")
        self.run_cli("--rebuild")
        self.assertFalse(any(r.get("source_missing") for r in self.rows()))  # found again: an ordinary record

    def test_a_moved_ledger_counts_once_and_rows_without_an_id_are_only_marked(self):
        lines(self.ledger, [self.settle, {**self.settle, "kind": "reservation", "id": "r2"}, {k: v for k, v in self.settle.items() if k != "id"}])
        self.run_cli()
        lines(self.ledger, [self.settle, {**self.settle, "id": "r2"}, {k: v for k, v in self.settle.items() if k != "id"}])
        cfg = self.home / "resources.json"
        moved = self.d / "elsewhere" / "spend.jsonl"
        moved.parent.mkdir()
        self.ledger.rename(moved)
        cfg.write_text(cfg.read_text(encoding="utf-8").replace(json.dumps(str(self.ledger)), json.dumps(str(moved))), encoding="utf-8")
        out = self.run_cli("--rebuild")
        for part in ('"moved": 1', '"replaced_reservations": 1', '"source_missing": 1'):
            self.assertIn(part, out)
        self.assertEqual(len([r for r in self.rows() if r["source"] == "router_ledger"]), 4)  # r1, r2, the row without id, and its marked old copy

    def test_an_id_found_in_two_ledgers_is_not_guessed(self):
        self.run_cli()
        lines(self.d / "x" / "spend.jsonl", [self.settle])
        lines(self.d / "y" / "spend.jsonl", [self.settle])
        self.ledger.unlink()
        out = self.run_cli("--rebuild", "--ledger", str(self.d / "x" / "spend.jsonl"), "--ledger", str(self.d / "y" / "spend.jsonl"))
        self.assertIn('"source_missing": 1', out)

    def test_a_row_ingested_during_the_rebuild_is_kept_unmarked(self):
        self.run_cli()
        row = R.usage_row(source="router_ledger", native="h:late.jsonl:z:settle", ts="2026-12-21T00:00:00Z", account="paid", model="m", tokens={"in": 1}, mechanism="metered")
        real = R.ingest_claude

        def meanwhile(*a, **kw):
            R.Store(self.home).append_new([row])
            return real(*a, **kw)
        with mock.patch("taskrail.resources.ingest_claude", meanwhile):
            self.assertIn('"added_meanwhile": 1', self.run_cli("--rebuild"))
        self.assertIn(row, self.rows())

    def test_the_leftover_of_a_killed_rebuild_is_never_used(self):
        self.run_cli()
        stale = R.usage_row(source="router_ledger", native="h:x:stale:settle", ts="2026-12-21T00:00:00Z", account="paid", model="m", tokens={"in": 9}, mechanism="metered")
        lines(self.home / f"resources.jsonl.rebuild-{os.getpid()}", [stale])
        self.run_cli("--rebuild")
        self.assertEqual(self.totals(), self.EXPECTED)

    def test_records_that_have_no_source_are_kept_unmarked(self):
        self.run_cli()
        extra = [{"eid": "v", "kind": "validation", "ts": "2026-12-20T00:00:00Z", "account": "codex_pro", "ok": True},
                 {"eid": "c", "kind": "credit", "type": "grant", "ts": "2026-12-20T00:00:00Z", "account": "p", "usd": 5}]
        R.Store(self.home).append_new(extra)
        self.run_cli("--rebuild")
        self.assertEqual([r for r in self.rows() if r["eid"] in ("v", "c")], [{**e} for e in extra])

    def test_a_settled_call_replaces_its_reservation(self):
        lines(self.ledger, [{**self.settle, "kind": "reservation", "in": 9000, "usd": 2.0}])
        self.run_cli()
        lines(self.ledger, [{**self.settle, "kind": "reservation", "in": 9000, "usd": 2.0}, self.settle])
        self.run_cli()  # an ordinary ingest only appends: the report must not add the reservation to the bill
        self.assertEqual(self.totals(), self.EXPECTED)
        self.assertEqual(R.summarize(self.home, window=None)["total"]["usd_metered"], 0.5)
        self.assertIn('"replaced_reservations": 1', self.run_cli("--rebuild"))
        self.assertEqual(self.totals(), self.EXPECTED)

    def test_a_reservation_without_an_id_is_kept_when_its_ledger_is_gone(self):
        lines(self.ledger, [{k: v for k, v in {**self.settle, "kind": "reservation"}.items() if k != "id"}])
        self.run_cli()
        self.ledger.unlink()
        self.assertIn('"source_missing": 1', self.run_cli("--rebuild"))
        self.assertEqual(len([r for r in self.rows() if r["source"] == "router_ledger"]), 1)

    def test_interrupted_rebuild_leaves_the_old_store(self):
        self.run_cli()
        before = self.store.read_bytes()
        for target in ("taskrail.resources.ingest_claude", "taskrail.resources.ingest_ledger", "taskrail.resources.os.replace"):
            with self.subTest(target), mock.patch(target, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.run_cli("--rebuild")
            self.assertEqual(self.store.read_bytes(), before)
        self.run_cli("--rebuild")
        self.assertEqual(self.totals(), self.EXPECTED)

    def test_a_locked_store_is_not_replaced(self):
        self.run_cli()
        before = self.store.read_bytes()
        side = self.d / "staged.jsonl"
        side.write_bytes(b"")
        with mock.patch("taskrail.resources.file_lock", lambda p: contextlib.nullcontext(False)), self.assertRaises(PermissionError):
            R.Store(self.home).archive_derived(side)
        self.assertEqual(self.store.read_bytes(), before)

    def test_rebuild_refuses_a_partial_reading(self):
        self.run_cli()
        with self.assertRaises(SystemExit):
            self.run_cli("--rebuild", "--since", "2026-12-20")

    def test_ingest_writes_only_inside_the_home_and_leaves_settings_alone(self):
        self.ledger.write_text(self.ledger.read_text(encoding="utf-8") + "{torn\n", encoding="utf-8")
        for f in ("impact/config.json", "router.json"):
            lines(self.home / f, [{"consent": "private"}])
        settings = [self.home / f for f in ("impact/config.json", "router.json", "resources.json")]

        def state():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.d.rglob("*") if p.is_file() and (self.home not in p.parents or p in settings)}
        before = state()
        self.run_cli()
        self.run_cli("--rebuild")
        self.assertEqual(state(), before)


if __name__ == "__main__":
    unittest.main()
