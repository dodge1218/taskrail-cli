import inspect, json, pathlib, subprocess, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKER = r'''
import sys, json, pathlib
sys.path.insert(0, sys.argv[1])
from taskrail import ledgerio
log, cap = sys.argv[2], int(sys.argv[3])
def precheck():
    rows, _ = ledgerio.read_ledger(log, record=False)
    if len(rows) >= cap:
        raise OverflowError("cap reached")
try:
    ledgerio.append_line(log, json.dumps({"kind": "reservation", "usd": 1.0}), precheck=precheck)
    print("reserved")
except OverflowError:
    print("refused")
'''


class AtomicReservation(unittest.TestCase):
    """Independent review item 1: check and reserve must be one step, or concurrent workers overspend a hard cap."""

    def test_concurrent_processes_cannot_exceed_the_cap(self):
        with tempfile.TemporaryDirectory() as t:
            log = str(pathlib.Path(t) / "spend.jsonl")
            procs = [subprocess.Popen([sys.executable, "-c", WORKER, str(ROOT), log, "3"], stdout=subprocess.PIPE, text=True) for _ in range(10)]
            out = [p.communicate()[0].strip() for p in procs]
            self.assertEqual(out.count("reserved"), 3, out)
            self.assertEqual(out.count("refused"), 7, out)
            self.assertEqual(len(pathlib.Path(log).read_text().splitlines()), 3)

    def test_crash_fragment_is_isolated_and_flags_the_ledger(self):
        from taskrail import ledgerio
        with tempfile.TemporaryDirectory() as t:
            log = pathlib.Path(t) / "spend.jsonl"
            log.write_bytes(b'{"kind":"reservation","usd":1.0}\n{"kind":"reserv')  # a short write: no trailing newline
            ledgerio.append_line(log, json.dumps({"kind": "reservation", "usd": 2.0}))
            rows, bad = ledgerio.read_ledger(log)
            self.assertEqual([r["usd"] for r in rows], [1.0, 2.0])  # the new row is intact, not glued to the fragment
            self.assertEqual(len(bad), 1)  # the fragment is quarantined, so paid calls stop until an owner accepts it
            with self.assertRaises(ledgerio.LedgerUnreliable):
                ledgerio.require_reliable(log, free=False)

    def test_callers_reserve_through_the_precheck(self):
        from taskrail import router, routing
        self.assertIn("precheck=lambda: self.check(est)", inspect.getsource(router))
        self.assertIn("precheck=lambda: cap_check(acct, name, log)", inspect.getsource(routing))

    def test_busy_lock_fails_closed_when_a_cap_must_be_checked(self):
        from taskrail import ledgerio
        with tempfile.TemporaryDirectory() as t:
            log = pathlib.Path(t) / "s.jsonl"
            real = ledgerio.file_lock
            import contextlib
            @contextlib.contextmanager
            def never(path, timeout=10.0):
                yield False
            ledgerio.file_lock = never
            try:
                with self.assertRaises(OverflowError):
                    ledgerio.append_line(log, "{}", precheck=lambda: None)
                ledgerio.append_line(log, "{}")  # an unguarded spend row is still never dropped
                self.assertEqual(log.read_text().strip(), "{}")
            finally:
                ledgerio.file_lock = real


if __name__ == "__main__":
    unittest.main()
