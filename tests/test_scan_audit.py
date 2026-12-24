"""The audit reads only regular files below the folders it was given, in bounded pieces, and writes only its own report files."""
import contextlib
import io
import json
import os
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

from taskrail import audit


def _row(mid, out=7):
    return json.dumps({"type": "assistant", "timestamp": "2026-12-01T00:00:00Z", "requestId": "r" + mid,
                       "message": {"id": mid, "model": "claude-sonnet-5-5", "content": [],
                                   "usage": {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": out}}}) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.logs = self.root / "logs"
        self.logs.mkdir()
        (self.logs / "a.jsonl").write_text(_row("a"), encoding="utf8")
        self.other = self.root / "other"
        self.other.mkdir()

    def link(self, at, to, folder=False):
        try:
            os.symlink(to, at, target_is_directory=folder)
        except OSError:
            if not folder:
                self.skipTest("this account cannot create links")
            import _winapi
            _winapi.CreateJunction(str(to), str(at))

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = audit.main([str(x) for x in args])
        return code, out.getvalue() + err.getvalue()

    def scope(self, *paths):
        return audit.run_audit([str(p) for p in paths], [], audit.load_prices(None))["overall"]["scope"]


class Output(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)

    def test_linked_default_folder_is_refused(self):
        self.link(self.root / "taskrail-audit", self.other, folder=True)
        code, text = self.main(self.logs)
        self.assertEqual(list(self.other.iterdir()), [])
        self.assertEqual(code, 2)
        self.assertIn("is a link", text)

    def test_linked_folder_above_a_relative_output_is_refused(self):
        self.link(self.root / "x", self.other, folder=True)
        code, _ = self.main(self.logs, "--out", "x/y")
        self.assertEqual(list(self.other.iterdir()), [])
        self.assertEqual(code, 2)

    def test_linked_report_file_is_refused(self):
        kept = self.other / "kept.txt"
        kept.write_text("mine", encoding="utf8")
        for name in ("audit.json", "audit.md"):
            with self.subTest(name):
                out = self.root / ("out-" + name)
                out.mkdir()
                self.link(out / name, kept)
                code, _ = self.main(self.logs, "--out", out)
                self.assertEqual(kept.read_text(encoding="utf8"), "mine")
                self.assertEqual(code, 2)

    def test_folder_replaced_by_a_link_after_the_check(self):
        out = self.root / "out"
        real = audit.secrets.token_hex

        def swap(n):
            if not audit._is_link(os.lstat(out)):
                out.rename(self.root / "moved")
                self.link(out, self.other, folder=True)
            return real(n)
        if os.name == "nt":
            self.skipTest("needs folder descriptors")
        with mock.patch.object(audit.secrets, "token_hex", swap):
            self.main(self.logs, "--out", out)
        self.assertEqual(list(self.other.iterdir()), [])
        self.assertTrue((self.root / "moved" / "audit.md").is_file())

    def test_a_second_run_replaces_the_reports_and_leaves_nothing_else(self):
        for _ in range(2):
            self.assertEqual(self.main(self.logs, "--out", "new/deep")[0], 0)
        self.assertEqual(sorted(p.name for p in (self.root / "new/deep").iterdir()), ["audit.json", "audit.md"])


class Input(Base):
    def test_linked_transcript_is_not_read(self):
        (self.other / "b.txt").write_text(_row("b"), encoding="utf8")
        self.link(self.logs / "b.jsonl", self.other / "b.txt")
        self.assertEqual(self.scope(self.logs)["files"], 1)

    def test_linked_folder_below_the_root_is_not_entered(self):
        (self.other / "b.jsonl").write_text(_row("b"), encoding="utf8")
        self.link(self.logs / "sub", self.other, folder=True)
        res = audit.run_audit([str(self.logs)], [], audit.load_prices(None))
        self.assertEqual(res["overall"]["scope"]["files"], 1)
        self.assertEqual(res["input"]["links_skipped"], 1)
        self.assertIn("1 links below", audit.render_md(res | {"window": None}, "unknown", None))

    def test_a_named_root_may_be_a_link(self):
        self.link(self.root / "named", self.logs, folder=True)
        self.assertEqual(self.scope(self.root / "named")["calls_after_dedup"], 1)
        sub = self.logs / "s" / "subagents"
        sub.mkdir(parents=True)
        (sub / "x.jsonl").write_text(_row("x"), encoding="utf8")
        found = audit.discover([str(self.root / "named")])
        self.assertEqual([(r, s) for _, _, r, s in found], [("main", "a"), ("subagent", "s")])

    def test_named_file_may_be_a_link(self):
        self.link(self.root / "one.jsonl", self.logs / "a.jsonl")
        self.assertEqual(self.scope(self.root / "one.jsonl")["calls_after_dedup"], 1)

    def test_folder_with_a_transcript_name_does_not_stop_the_audit(self):
        (self.logs / "dir.jsonl").mkdir()
        self.assertEqual(self.scope(self.logs)["calls_after_dedup"], 1)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_named_pipe_is_not_opened(self):
        os.mkfifo(self.logs / "p.jsonl")
        with mock.patch.object(audit, "open", side_effect=AssertionError("opened"), create=True):
            res = audit.run_audit([str(self.logs)], [], audit.load_prices(None))
        self.assertTrue(res["input"]["partial"])

    def test_file_replaced_by_a_link_after_discovery(self):
        (self.other / "b.txt").write_text(_row("b") + _row("c"), encoding="utf8")
        real = audit.discover

        def swap(*a):
            found = real(*a)
            (self.logs / "a.jsonl").unlink()
            self.link(self.logs / "a.jsonl", self.other / "b.txt")
            return found
        with mock.patch.object(audit, "discover", swap):
            self.assertEqual(self.scope(self.logs)["files"], 0)


class Limits(Base):
    def test_a_long_record_is_never_held_in_memory(self):
        with open(self.logs / "long.jsonl", "wb") as f:
            for _ in range(32):
                f.write(b"x" * (1 << 20))
            f.write(b"\n" + _row("z").encode())
        with mock.patch.object(audit, "MAX_LINE_BYTES", 1 << 20):
            tracemalloc.start()
            try:
                n = self.scope(self.logs)["calls_after_dedup"]
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertEqual(n, 2)  # the record after the long one still counts
        self.assertLess(peak, 8 << 20)

    def test_each_limit_stops_with_a_warning(self):
        for name in "bcd":
            (self.logs / f"{name}.jsonl").write_text(_row(name) + _row(name + "2"), encoding="utf8")
        for limit in ("files=2", "bytes=500", "records=2", "calls=2"):
            with self.subTest(limit):
                out = self.root / limit.replace("=", "")
                code, text = self.main(self.logs, "--out", out, "--limit", limit, "--cache", self.root / ("c" + limit[:3]))
                self.assertEqual(code, 0)
                res = json.loads((out / "audit.json").read_text(encoding="utf8"))
                self.assertEqual(list(res["input"]["limits_reached"]), [limit.split("=")[0]])
                self.assertIn(res["overall"]["scope"]["calls_after_dedup"], range(1, 7))
                self.assertIn("PARTIAL COVERAGE", (out / "audit.md").read_text(encoding="utf8"))
                self.assertIn("PARTIAL COVERAGE", text)
                # what was read in part is not kept as if it were the whole file
                self.main(self.logs, "--out", out, "--cache", self.root / ("c" + limit[:3]))
                res = json.loads((out / "audit.json").read_text(encoding="utf8"))
                self.assertEqual((res["overall"]["scope"]["calls_after_dedup"], res["input"]["partial"]), (7, False))


class SpendLog(Base):
    def test_malformed_rows_are_counted_not_fatal(self):
        good = [{"kind": "settle", "usd": 0.5, "account": "paid"}, {"kind": "settle", "usd": 1, "account": "free"}, {"kind": "settle", "usd": None}, {"kind": "reservation", "usd": "x"}]
        bad = ["[]", "7", "null", '"x"', "{bad"] + [json.dumps({"kind": "settle", "usd": u}) for u in ("ten", [1], {"a": 1}, True, -1, 10**400, float("nan"), float("inf"))]
        bad.append(json.dumps({"kind": "settle", "usd": 1, "account": ["free"]}))
        log = self.root / "spend.jsonl"
        log.write_text("\n".join([json.dumps(g) for g in good] + bad) + "\n", encoding="utf8")
        s = audit.spend_log_summary(str(log))
        self.assertEqual((s["settle_rows"], s["cash_usd"], s["free_allocation_list_usd"], s["unparseable_lines"]), (3, 0.5, 1.0, len(bad)))
        code, _ = self.main(self.logs, "--out", self.root / "o", "--spend-log", log)
        self.assertEqual(code, 0)
        self.assertIn(f"{len(bad)} malformed rows", (self.root / "o" / "audit.md").read_text(encoding="utf8"))


if __name__ == "__main__":
    unittest.main()
