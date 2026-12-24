from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import os
import unittest
from pathlib import Path

from taskrail import ledgerio
from taskrail.router import Agent

REPO_ROOT = Path(__file__).resolve().parents[1]
GOOD = {"date": "2026-01-01", "account": "paid", "model": "m", "kind": "settle", "id": "a", "usd": 1.0}


def make_agent(root: Path, account: str, ledger_text: str, free: bool = False) -> Agent:
    (root / "t.md").write_text("task", encoding="utf-8")
    (root / ".env").write_text("OPENAI_API_KEY=x\n", encoding="utf-8")
    (root / "spend.jsonl").write_bytes(ledger_text.encode("utf-8"))
    cfg = {"tiers": {"cheap": "m"}, "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}},
           "accounts": {"free": {"env_file": ".env", "limit": "none", "free": True},
                        "paid": {"env_file": ".env", "limit": "usd", "credit_usd": 100.0, "free": free}}}
    (root / "router.json").write_text(json.dumps(cfg), encoding="utf-8")
    a = argparse.Namespace(root=str(root), config=str(root / "router.json"), task="t.md", tier="cheap",
                           account=account, effort="low", allow=None, log=None, web=False)
    return Agent(a)


class MalformedRecordTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.text = json.dumps(GOOD) + "\n232}\n" + json.dumps({**GOOD, "id": "b"}) + "\n"

    def tearDown(self):
        self.tmp.cleanup()

    def test_malformed_record_is_preserved_flagged_and_ledger_untouched(self):
        ag = make_agent(self.root, "free", self.text)
        before = (self.root / "spend.jsonl").read_bytes()
        with contextlib.redirect_stderr(io.StringIO()):
            rows = ag._read_ledger()
        self.assertEqual(len(rows), 2)
        self.assertEqual((self.root / "spend.jsonl").read_bytes(), before)  # never rewritten
        q = [json.loads(x) for x in (self.root / "spend.jsonl.quarantine.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["text"], "232}")
        self.assertEqual(q[0]["line"], 2)
        self.assertEqual(q[0]["sha256"], hashlib.sha256(b"232}").hexdigest())
        st = ledgerio.status(self.root / "spend.jsonl")
        self.assertTrue(st["flagged"] and st["blocking"])
        # re-reading does not duplicate the quarantine record
        with contextlib.redirect_stderr(io.StringIO()):
            ag._read_ledger()
        self.assertEqual(len((self.root / "spend.jsonl.quarantine.jsonl").read_text(encoding="utf-8").splitlines()), 1)

    def test_paid_call_is_blocked_but_free_workload_continues(self):
        paid = make_agent(self.root, "paid", self.text)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OverflowError) as cm:
            paid.check(1000)
        self.assertIn("cannot be established", str(cm.exception))
        free = make_agent(self.root, "free", self.text)
        with contextlib.redirect_stderr(io.StringIO()):
            free.check(1000)  # no exception

    def test_accept_requires_note_applies_haircut_and_new_damage_reblocks(self):
        led = self.root / "spend.jsonl"
        paid = make_agent(self.root, "paid", self.text)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OverflowError):
            paid.check(1000)
        with self.assertRaises(ValueError):
            ledgerio.accept(led, "  ", 1.0)
        ledgerio.accept(led, "reconciled against provider export; at most 2 lost rows", 40.0)
        self.assertEqual(ledgerio.require_reliable(led), 40.0)
        audit = (self.root / "spend.jsonl.audit.jsonl").read_text(encoding="utf-8")
        self.assertIn("reconciled", audit)
        # credit 100, recorded spend 2.0 + haircut 40 -> 58 left: a 1k-token call passes, spend is counted with haircut
        with contextlib.redirect_stderr(io.StringIO()):
            paid.check(1000)
        paid.acct["credit_usd"] = 42.0  # 100-58: only 42 of credit -> left = 42-2-40 = 0 -> exhausted
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(OverflowError) as cm:
            paid.check(1000)
        self.assertIn("credit exhausted", str(cm.exception))
        # a NEW malformed line is not covered by the earlier acceptance
        with led.open("ab") as f:
            f.write(b"{broken\n")
        with self.assertRaises(ledgerio.LedgerUnreliable):
            ledgerio.require_reliable(led)

    def test_in_flight_last_line_is_not_malformed(self):
        led = self.root / "spend.jsonl"
        led.write_bytes((json.dumps(GOOD) + "\n" + '{"date": "2026-01-01", "acc').encode("utf-8"))
        rows, bad = ledgerio.read_ledger(led)
        self.assertEqual((len(rows), len(bad)), (1, 0))
        self.assertFalse(ledgerio.status(led)["flagged"])


class ConcurrencyTest(unittest.TestCase):
    def test_concurrent_processes_never_tear_or_lose_a_row(self):
        with tempfile.TemporaryDirectory() as t:
            log = Path(t) / "shared.jsonl"
            code = ("import json, sys\n"
                    "from taskrail.ledgerio import append_line\n"
                    "for i in range(150):\n"
                    "    append_line(sys.argv[1], json.dumps({'w': sys.argv[2], 'i': i, 'pad': 'x' * 3000}))\n")
            procs = [subprocess.Popen([sys.executable, "-c", code, str(log), str(n)], cwd=REPO_ROOT)
                     for n in range(6)]
            for p in procs:
                self.assertEqual(p.wait(timeout=180), 0)
            rows, bad = ledgerio.read_ledger(log)
            self.assertEqual((len(rows), len(bad)), (900, 0))
            self.assertEqual(len({(r["w"], r["i"]) for r in rows}), 900)  # none lost, none duplicated


    def test_rows_written_without_the_lock_are_not_lost(self):   # the lock could not be had in time: the row is written anyway
        with tempfile.TemporaryDirectory() as t:
            log = Path(t) / "shared.jsonl"
            code = ("import contextlib, json, sys\n"
                    "from taskrail import ledgerio\n"
                    "@contextlib.contextmanager\n"
                    "def busy(path, timeout=10.0): yield False\n"
                    "ledgerio.file_lock = busy\n"
                    "for i in range(150):\n"
                    "    ledgerio.append_line(sys.argv[1], json.dumps({'w': sys.argv[2], 'i': i, 'pad': 'x' * 3000}))\n")
            procs = [subprocess.Popen([sys.executable, "-c", code, str(log), str(n)], cwd=REPO_ROOT) for n in range(6)]
            self.assertEqual([p.wait(timeout=180) for p in procs], [0] * 6)
            rows, bad = ledgerio.read_ledger(log)
            self.assertEqual((len({(r["w"], r["i"]) for r in rows}), len(rows), len(bad)), (900, 900, 0))


class VendoredCopiesTest(unittest.TestCase):
    # optional: os.pathsep-separated paths of other projects' vendored copies of ledgerio.py
    COPIES = [Path(x) for x in os.environ.get("TASKRAIL_VENDORED_LEDGERIO", "").split(os.pathsep) if x]

    def test_vendored_copies_are_byte_identical_to_canonical(self):
        canon = (REPO_ROOT / "taskrail" / "ledgerio.py").read_bytes()
        found = [c for c in self.COPIES if c.exists()]
        if not found:
            self.skipTest("set TASKRAIL_VENDORED_LEDGERIO to run this")
        for c in found:
            self.assertEqual(c.read_bytes(), canon, f"{c} drifted from taskrail/ledgerio.py")


if __name__ == "__main__":
    unittest.main()
