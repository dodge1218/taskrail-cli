from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import os
import unittest
from pathlib import Path

from taskrail import ledgerdb

REPO_ROOT = Path(__file__).resolve().parents[1]
# optional: point at a real ledger to prove the import on live data (it is only ever copied, never opened for writing)
LIVE = Path(os.environ.get("TASKRAIL_LIVE_LEDGER", "/nonexistent/ledger.jsonl"))


class ReservationTest(unittest.TestCase):
    def test_concurrent_reservations_never_oversubscribe_the_limit(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "l.db"
            ledgerdb.connect(path).close()
            code = ("import sys\nfrom taskrail import ledgerdb\n"
                    "db = ledgerdb.connect(sys.argv[1]); ok = 0\n"
                    "for _ in range(10):\n"
                    "    try: ledgerdb.reserve(db, 'paid', 1.0, 10.0); ok += 1\n"
                    "    except OverflowError: pass\n"
                    "print(ok)\n")
            procs = [subprocess.Popen([sys.executable, "-c", code, str(path)], cwd=REPO_ROOT, stdout=subprocess.PIPE, text=True)
                     for _ in range(6)]
            granted = sum(int(p.communicate(timeout=120)[0]) for p in procs)
            self.assertEqual(granted, 10)  # 60 attempts of $1 against a $10 limit: exactly 10 win
            db = ledgerdb.connect(path)
            self.assertAlmostEqual(ledgerdb.outstanding(db, "paid"), 10.0)
            db.close()

    def test_settle_replaces_reservation_and_is_single_use(self):
        with tempfile.TemporaryDirectory() as t:
            db = ledgerdb.connect(Path(t) / "l.db")
            rid = ledgerdb.reserve(db, "paid", 5.0, 10.0)
            self.assertAlmostEqual(ledgerdb.outstanding(db, "paid"), 5.0)
            ledgerdb.settle(db, rid, 0.25, 100, 0, 10)
            self.assertAlmostEqual(ledgerdb.outstanding(db, "paid"), 0.25)
            with self.assertRaises(ValueError):
                ledgerdb.settle(db, rid, 0.25)
            db.close()

    def test_corrections_count_for_the_balance_and_the_limit(self):
        with tempfile.TemporaryDirectory() as t:
            db = ledgerdb.connect(Path(t) / "l.db")
            rid = ledgerdb.reserve(db, "paid", 10.0, 20.0)
            ledgerdb.settle_unknown(db, rid)
            ledgerdb.settle(db, rid, 14.0)  # more than was reserved
            self.assertAlmostEqual(ledgerdb.outstanding(db, "paid"), 14.0)
            with self.assertRaises(OverflowError):
                ledgerdb.reserve(db, "paid", 6.5, 20.0)
            low = ledgerdb.reserve(db, "paid", 6.0, 20.0)
            ledgerdb.settle_unknown(db, low)
            ledgerdb.settle(db, low, 1.0)
            self.assertAlmostEqual(ledgerdb.outstanding(db, "paid"), 15.0)
            ledgerdb.reserve(db, "paid", 5.0, 20.0)
            db.close()


class ImportTest(unittest.TestCase):
    def test_import_is_lossless_idempotent_and_keeps_identical_rows(self):
        with tempfile.TemporaryDirectory() as t:
            j = Path(t) / "s.jsonl"
            row = json.dumps({"date": "2026-01-01", "ts": "2026-01-01T00:00:00+00:00", "account": "paid", "model": "m", "in": 5, "out": 1, "usd": 0.5})
            j.write_text(row + "\n" + row + "\n232}\n" + row + "\n", encoding="utf-8")
            before = j.read_bytes()
            db = ledgerdb.connect(Path(t) / "l.db")
            self.assertEqual(ledgerdb.import_jsonl(db, j), (3, 0, 1))  # identical rows are NOT collapsed
            self.assertEqual(ledgerdb.import_jsonl(db, j), (0, 3, 0))  # re-import adds nothing
            self.assertEqual(j.read_bytes(), before)
            self.assertAlmostEqual(ledgerdb.outstanding(db, "paid"), 1.5)
            self.assertEqual(db.execute("SELECT text FROM quarantine").fetchone()[0], "232}")
            db.close()

    @unittest.skipUnless(LIVE.exists(), "set TASKRAIL_LIVE_LEDGER to a ledger file to run this")
    def test_live_ledger_import_matches_independent_jsonl_totals(self):
        snapshot = Path(tempfile.mkdtemp()) / "snap.jsonl"
        snapshot.write_bytes(LIVE.read_bytes())  # work on a copy; never open the live file for writing
        db = ledgerdb.connect(snapshot.with_suffix(".db"))
        t0 = time.time()
        n, dup, bad = ledgerdb.import_jsonl(db, snapshot)
        secs = time.time() - t0
        rows = [json.loads(l) for l in snapshot.read_text(encoding="utf-8").split("\n")[:-1] if l.strip().startswith("{")]
        self.assertEqual(n + bad, len(rows) + bad)
        for acct in ("free", "paid"):
            settled = {r["id"] for r in rows if r.get("kind") == "settle"}
            want = sum((r.get("usd") or 0) for r in rows if r.get("account", "free") == acct
                       and not (r.get("kind") == "reservation" and r["id"] in settled))
            self.assertAlmostEqual(ledgerdb.outstanding(db, acct), want, places=6)
        db.close()
        self.assertLess(secs, 30)
        print(f"\n[import of {len(rows)} live rows: {secs:.2f}s]")


if __name__ == "__main__":
    unittest.main()
