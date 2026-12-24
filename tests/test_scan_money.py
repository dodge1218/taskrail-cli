"""The spend ledger only grows: lost or changed rows stop paid calls, within a run and across runs. Imported ledgers are checked."""
import argparse, contextlib, io, json, os, pathlib, shutil, subprocess, sys, tempfile, unittest
from unittest import mock

from taskrail import impact, ledgerio, router

REPO = pathlib.Path(__file__).resolve().parents[1]
ROW = {"date": "2026-01-01", "account": "paid", "model": "m", "kind": "settle", "in": 1, "cached": 0, "out": 1, "usd": 2.0}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = pathlib.Path(t.name)
        self.home = self.d / "home"
        p = mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(self.home), "TASKRAIL_IMPACT_HOME": str(self.d / "impact")})
        p.start(); self.addCleanup(p.stop)
        for k in ("TASKRAIL_USAGE_FILE", "TASKRAIL_MAX_TOKENS", "TASKRAIL_MAX_USD"):
            os.environ.pop(k, None)


class History(Base):
    def setUp(self):
        super().setUp()
        (self.d / "led").mkdir()
        self.log = self.d / "led" / "spend.jsonl"
        self.log.write_bytes(b"".join(json.dumps({**ROW, "id": str(i)}).encode() + b"\n" for i in range(3)))

    def agent(self, **acct):
        (self.d / ".env").write_text("OPENAI_API_KEY=x\n", encoding="utf-8")
        cfg = {"tiers": {"cheap": "m"}, "usd_per_1m": {"m": {"in": 1, "cached": 1, "out": 1}}, "spend_log": str(self.log), "daily_token_cap": {"m": 10**9},
               "accounts": {"paid": {"env_file": ".env", "limit": "usd", "credit_usd": 100.0, **acct}}}
        (self.d / "router.json").write_text(json.dumps(cfg), encoding="utf-8")
        ag = router.Agent(argparse.Namespace(root=str(self.d), config=str(self.d / "router.json"), task="t.md", tier="cheap", account="paid",
                                             effort="low", allow=None, log=None, web=False))
        ag.sent = 0

        def send(*_):
            ag.sent += 1
            return {"id": "r"}, 10, 0, 0, 5, 0
        ag._send_openai = send
        return ag

    def new_process(self):
        getattr(ledgerio, "_SEEN", {}).clear()

    def refused(self, ag, text):
        n = ag.sent
        with self.assertRaises(OverflowError) as cm:
            ag.call([])
        self.assertIn(text, str(cm.exception))
        self.assertEqual(ag.sent, n)

    def test_a_ledger_that_loses_rows_stops_the_run(self):
        start = self.log.read_bytes()
        damage = {"deleted": (self.log.unlink, "shorter"), "emptied": (lambda: self.log.write_bytes(b""), "shorter"),
                  "older copy": (lambda: self.log.write_bytes(start), "shorter"),
                  "same length": (lambda: self.log.write_bytes(self.log.read_bytes().replace(b"2.0", b"0.0")), "earlier part")}
        for name, (act, text) in damage.items():
            for wipe in (False, True):  # also when the checkpoint file goes with it: this process remembers
                with self.subTest(name, wipe=wipe):
                    self.new_process(); shutil.rmtree(self.home, ignore_errors=True); self.log.write_bytes(start)
                    ag = self.agent()
                    ag.call([]); ag.call([])
                    act()
                    if wipe:
                        shutil.rmtree(self.home)
                    self.refused(ag, text)
                    self.refused(self.agent(), text)  # a second worker or a dearer tier of the same process

    def test_the_next_run_notices_and_accept_goes_on(self):
        start = self.log.read_bytes()
        self.agent().call([])
        self.new_process()
        self.agent().call([])  # nothing happened in between
        self.log.write_bytes(start)
        self.new_process()
        self.refused(self.agent(), "accept <ledger>")
        r = subprocess.run([sys.executable, "-m", "taskrail.ledgerio", "accept", str(self.log), "--note", "checked", "--haircut-usd", "95"],
                           cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.new_process()
        self.refused(self.agent(), "credit exhausted")  # 6 recorded + 95 for the lost rows
        note = self.log.with_name(self.log.name + ".unreliable"); kept = note.read_bytes(); note.unlink()
        self.refused(self.agent(), "credit exhausted")  # the amount does not depend on the note beside the ledger
        note.write_bytes(kept)
        ledgerio.accept(self.log, "the provider shows less", 1)
        self.agent().call([])
        ledgerio.accept(self.log, "again")
        self.assertEqual(ledgerio.status(self.log)["haircut_usd"], 1.0)  # not given: kept
        for bad in (float("nan"), -1):
            with self.assertRaises(ValueError):
                ledgerio.accept(self.log, "x", bad)

    def test_rows_of_other_writers_are_fine(self):
        ag = self.agent()
        ag.call([])
        with self.log.open("ab") as f:  # a writer that knows no checkpoint
            f.write(json.dumps({**ROW, "id": "other"}).encode() + b"\n")
        ag.call([])
        self.new_process()
        self.agent().call([])

    def test_a_damaged_checkpoint_is_not_a_missing_one(self):
        self.agent().call([])
        [cp] = (self.home / "ledger-checkpoints").glob("*.json")
        cp.write_text("{", encoding="utf-8")
        self.new_process()
        self.refused(self.agent(), "checkpoint")
        cp.unlink()
        self.agent().call([])
        self.assertTrue(cp.exists())

    def test_a_ledger_replaced_between_check_and_write_sends_nothing(self):
        ag, start = self.agent(), self.log.read_bytes()
        ag.call([])
        real, left = ledgerio._write_all, [1]

        def write(fd, data):
            real(fd, data)
            if left and b"reservation" in data:
                left.pop()
                self.log.write_bytes(start)
        with mock.patch.object(ledgerio, "_write_all", write):
            self.refused(ag, "replaced")

    def test_free_account_with_a_cap_is_checked_and_one_without_is_not(self):
        start = self.log.read_bytes()
        ag = self.agent(free=True, limit="daily_token_cap")
        ag.call([])
        self.log.write_bytes(start)
        self.refused(ag, "shorter")
        self.agent(free=True, limit="none").check(10)

    def test_several_processes_share_one_ledger(self):
        code = ("import sys, json\nfrom taskrail import ledgerio as L\n"
                "for i in range(15): L.append_line(sys.argv[1], json.dumps({'kind': 'settle', 'usd': 1.0, 'id': sys.argv[2] + str(i)}), precheck=lambda: L.require_reliable(sys.argv[1]))\n")
        ps = [subprocess.Popen([sys.executable, "-c", code, str(self.log), f"w{n}-"], cwd=REPO, stderr=subprocess.PIPE, text=True) for n in range(4)]
        self.assertEqual([p.communicate()[1] for p in ps], [""] * 4)
        ledgerio.check_history(self.log)
        self.assertEqual(len(ledgerio.read_ledger(self.log)[0]), 63)
        [cp] = (self.home / "ledger-checkpoints").glob("*.json")
        self.assertEqual(json.loads(cp.read_text(encoding="utf-8"))["length"], self.log.stat().st_size)

    def test_a_model_command_may_not_accept(self):
        ag = self.agent()
        for cmd in ("python -m taskrail.ledgerio accept x --note y", "rm ~/.taskrail/ledger-checkpoints/*"):
            self.assertEqual(ag.tool("run", {"cmd": cmd}), "DENIED by policy")


class Import(Base):
    def ledger(self, name, rows):
        p = self.d / name
        p.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows), encoding="utf-8")
        return p

    def row(self, i, **kw):
        return {"kind": "settle", "id": i, "ts": 1797800000, "in": 10, "out": 1, "usd": 1.0, "model": "m", **kw}

    def total(self):
        return round(sum(r["usd"] for r in impact.load_receipts().values()), 6)

    def test_impossible_amounts_are_not_imported(self):
        bad = [self.row("n", usd=-50), self.row("nan", usd=float("nan")), self.row("inf", usd=float("inf")), self.row("b", usd=True),
               self.row("huge", usd=1e14), self.row("tok", **{"in": -5}), self.row("date", ts="soon"), "[1]", "not json"]
        p = self.ledger("a.jsonl", [self.row("ok"), *bad])
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(impact.ingest_ledger(p), 1)
            self.assertEqual(self.total(), 1.0)
            self.assertEqual((err.getvalue(), impact.ingest_ledger(p, warn=True)), ("", 0))
        self.assertIn("9 row(s)", err.getvalue())
        self.assertEqual([x.name for x in self.d.glob("a.jsonl*")], ["a.jsonl"])  # nothing written next to an imported file

    def test_another_ledger_cannot_replace_a_receipt(self):
        a = self.ledger("a.jsonl", [self.row("x"), self.row("y")])
        impact.ingest_ledger(a)
        self.assertEqual(impact.ingest_ledger(self.ledger("b.jsonl", [self.row("z"), self.row("y", usd=0.0)])), 1)
        self.assertEqual(self.total(), 3.0)
        self.assertEqual(impact.ingest_ledger(self.ledger("copy.jsonl", [self.row("x"), self.row("y")])), 0)  # the same ledger elsewhere
        self.ledger("a.jsonl", [self.row("x"), self.row("y", usd=4.0)])
        self.assertEqual(impact.ingest_ledger(a), 1)  # its own ledger may correct it
        self.assertEqual(self.total(), 6.0)

    def test_receipts_of_earlier_versions_stay_and_count_once(self):
        a = self.ledger("a.jsonl", [self.row("x"), self.row("y")])
        impact.ingest_ledger(a)
        old = [{k: v for k, v in {**r, "receipt_id": r["row"]}.items() if k not in ("origin", "row")} for r in impact.load_receipts().values()]
        poison = {**old[0], "receipt_id": "r_bad", "usd": float("nan")}
        impact.receipts_path().write_text("".join(json.dumps(r) + "\n" for r in [*old, poison]), encoding="utf-8")
        self.assertEqual(self.total(), 2.0)
        self.assertEqual((impact.ingest_ledger(a), impact.ingest_ledger(a)), (0, 0))
        self.assertEqual({r["receipt_id"] for r in impact.load_receipts().values()}, {r["receipt_id"] for r in old})
        self.assertEqual(impact.ingest_ledger(self.ledger("b.jsonl", [self.row("z"), self.row("y", usd=0.0)])), 1)
        self.assertEqual(self.total(), 3.0)


if __name__ == "__main__":
    unittest.main()
