"""CLI lanes of the router: a reservation ends with its request, also on timeout, interrupt and a hard kill (JSONL ledger)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from taskrail import cli, routing, shell
from taskrail.ledgerdb import owner

REPO = Path(__file__).resolve().parents[1]
RUN = ("import json, sys; from pathlib import Path; from taskrail import routing; r = Path(sys.argv[1]); cfg = json.loads((r / 'cfg.json').read_text())\n"
       "routing.run_cli(cfg, 'v', 't', r, r / 'spend.jsonl', 'p/t.md', r)")


class CliReservationTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.log = self.root / "spend.jsonl"
        self.acct = {"kind": "cli", "paid": True, "cmd": [sys.executable, "-c", "print('ok')"], "credit_usd": 0.10, "usd_per_request": 0.05}
        self.cfg = {"accounts": {"v": self.acct}}

    def slow(self):
        self.acct["cmd"] = [sys.executable, "-c", "import os, time; f = open('up.new', 'w'); f.write(str(os.getpid())); f.close(); os.replace('up.new', 'up'); time.sleep(60)"]

    def run_lane(self):
        return routing.run_cli(self.cfg, "v", "t", self.root, self.log, "p/t.md", self.root)

    def rows(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def check_unknown(self, rows, error):
        self.assertEqual([r["kind"] for r in rows], ["reservation", "settle"])
        s = rows[1]
        self.assertEqual((s["id"], s["usd"], s["usage"], s["error"]), (rows[0]["id"], 0.05, "unknown", error))
        self.assertNotEqual(s["exit"], 0)

    def test_timeout_is_settled_in_full_as_an_estimate(self):
        self.slow()
        self.acct["timeout_s"] = 1
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_lane()
        self.check_unknown(self.rows(), "TimeoutExpired")

    def test_interrupt_is_settled(self):
        with mock.patch.object(shell, "run_tree", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_lane()
        self.check_unknown(self.rows(), "KeyboardInterrupt")

    def test_tokens_reported_before_a_timeout_are_kept_as_a_lower_bound(self):
        from taskrail import codexpro
        self.acct["usage_format"] = "codex"
        with mock.patch.object(shell, "run_tree", side_effect=subprocess.TimeoutExpired("x", 1, output="stream")), \
                mock.patch.object(codexpro, "usage_from_stdout", return_value=(100, 40, 7, 0)), self.assertRaises(subprocess.TimeoutExpired):
            self.run_lane()
        s = self.rows()[1]
        self.assertEqual((s["in"], s["cached"], s["out"], s["usd"], s["usage"]), (100, 40, 7, 0.05, "partial"))

    def start(self):
        self.slow()
        (self.root / "cfg.json").write_text(json.dumps(self.cfg), encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-c", RUN, str(self.root)], cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=0x08000000 if os.name == "nt" else 0, start_new_session=True)
        end = time.time() + 30
        while not (self.root / "up").exists():  # the request runs, so it is reserved and TaskRail's signal handling is in place
            self.assertLess(time.time(), end)
            time.sleep(0.05)
        self.addCleanup(self.end_worker, int((self.root / "up").read_text()))   # a killed run cannot stop its worker
        return p

    def end_worker(self, pid):
        end = time.time() + 10
        while cli.pid_alive(pid) and time.time() < end:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            time.sleep(0.1)

    @unittest.skipIf(os.name == "nt", "POSIX signal")
    def test_sigterm_is_settled(self):
        p = self.start()
        p.terminate()
        p.wait(30)
        self.check_unknown(self.rows(), "SystemExit")

    def test_a_hard_kill_is_settled_by_the_next_request_once(self):
        p = self.start()
        p.kill()
        p.wait(30)
        self.assertEqual([r["kind"] for r in self.rows()], ["reservation"])
        self.acct["cmd"] = [sys.executable, "-c", "print('ok')"]
        self.run_lane()
        rows = self.rows()
        self.check_unknown([r for r in rows if r["id"] == rows[0]["id"]], "owner ended without settling")
        self.assertAlmostEqual(sum(r["usd"] for r in rows if r["kind"] == "settle"), 0.10)
        routing.reconcile_cli(self.log)
        self.assertEqual(self.rows(), rows)

    def test_two_processes_reconcile_at_once(self):
        dead = {**owner(), "started": "Wed Jan  1 00:00:00 2020"}  # a time in the form of `ps`, for systems where it comes from there
        with self.log.open("w", encoding="utf-8") as f:
            for i in range(20):
                f.write(json.dumps({"kind": "reservation", "id": str(i), "account": "v", "model": "cli:x", "usd": 0.05, "requests": 1, "owner": dead}) + "\n")
        code = "import sys; from taskrail import routing; routing.reconcile_cli(sys.argv[1])"
        ps = [subprocess.Popen([sys.executable, "-c", code, str(self.log)], cwd=REPO, creationflags=0x08000000 if os.name == "nt" else 0) for _ in range(3)]
        self.assertEqual([p.wait(60) for p in ps], [0] * 3)
        self.assertEqual(sorted(int(r["id"]) for r in self.rows() if r["kind"] == "settle"), list(range(20)))

    def test_live_foreign_ownerless_and_api_reservations_are_left_alone(self):
        me = owner()
        base = {"kind": "reservation", "account": "v", "model": "cli:x", "usd": 0.05}
        rows = [{**base, "id": "a", "owner": me}, {**base, "id": "b", "owner": {**me, "started": "1.2", "where": "x"}}, {**base, "id": "c"},
                {**base, "id": "d", "model": "gpt", "owner": {**me, "started": "1.2"}}]
        self.log.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        routing.reconcile_cli(self.log)
        self.assertEqual(self.rows(), rows)

    def test_a_late_settle_adds_tokens_and_no_second_charge(self):
        base = {"id": "a", "account": "v", "model": "cli:x", "usd": 0.05, "requests": 1}
        routing.settle_row(self.log, {**base, "kind": "settle", "usage": "unknown"})
        routing.settle_row(self.log, {**base, "kind": "settle", "in": 9, "out": 1})
        rows = self.rows()
        self.assertEqual([(r["kind"], r["usd"]) for r in rows], [("settle", 0.05), ("correction", 0.0)])
        self.assertEqual(rows[1]["in"], 9)
        routing.settle_row(self.log, {**base, "kind": "settle", "in": 9, "out": 1})
        self.assertEqual(self.rows(), rows)

    def test_without_the_lock_only_the_owner_writes(self):
        append = routing.append_line

        def busy(log, text, precheck=None):
            if precheck:
                raise OverflowError("ledger busy")
            append(log, text)
        row = {"kind": "settle", "id": "a", "account": "v", "model": "cli:x", "usd": 0.05}
        with mock.patch.object(routing, "append_line", busy):
            routing.settle_row(self.log, row, owned=False)
            self.assertEqual(self.rows(), [])
            routing.settle_row(self.log, row)
        self.assertEqual(len(self.rows()), 1)

    def test_the_usage_report_calls_a_cut_off_request_an_estimate(self):
        from taskrail import resources
        routing.settle_row(self.log, {"kind": "settle", "id": "a", "account": "v", "model": "cli:x", "ts": "2026-12-20T00:00:00Z", "usd": 0.05, "in": 0, "out": 0, "usage": "unknown"})
        rows, _ = resources.ingest_ledger({"accounts": {}}, {}, self.log)
        self.assertEqual((rows[0]["usd_metered"], rows[0]["q"]["usd_metered"], rows[0]["q"]["tokens"]), (0.05, "estimated", "unavailable"))  # the charge is an estimate, the tokens are not known

    def test_the_tokens_of_a_late_correction_reach_the_usage_reports(self):
        from taskrail import impact, resources
        base = {"id": "a", "account": "v", "model": "cli:x", "ts": "2026-12-20T00:00:00Z", "usd": 0.05, "requests": 1}
        routing.settle_row(self.log, {**base, "kind": "settle", "in": 0, "out": 0, "usage": "unknown"})
        routing.settle_row(self.log, {**base, "kind": "settle", "in": 9, "out": 1, "usage": "observed"})
        rows, _ = resources.ingest_ledger({"accounts": {}}, {}, self.log)
        self.assertEqual([(sum(r["tokens"].values()), r["q"]["tokens"], r["usd_metered"]) for r in rows], [(10, "observed", 0.05)])
        got = []
        with mock.patch.object(impact, "load_receipts", dict), mock.patch.object(impact, "record", lambda u: got.append(u) or True):
            impact.ingest_ledger(self.log)
        self.assertEqual([(u["fresh"], u["output"], u["usd"], u.get("unreported", 0)) for u in got], [(9, 1, 0.05, 0)])


if __name__ == "__main__":
    unittest.main()
