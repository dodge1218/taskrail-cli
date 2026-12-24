"""Reservations end with their work: cancel, signals, hard kill, failure, timeout, unreadable usage (no model, no OpenClaw)."""
import glob, hashlib, json, os, shutil, signal, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("TASKRAIL_SRC", os.path.abspath(os.path.join(HERE, "..", "..", "..")))
import dispatch, mcp_server, run  # noqa: E402
from taskrail import ledgerdb  # noqa: E402

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
POSIX = unittest.skipIf(os.name == "nt", "POSIX signals and process groups")


def wait_for(cond, s=20):
    end = time.time() + s
    while not cond():
        if time.time() > end:
            raise AssertionError("condition not reached in time")
        time.sleep(0.05)


def plugin_name(base, agent, sid):
    """How OpenClaw's OpenShell plugin names the sandbox of a session, written down a second time and independent of run.py."""
    place = hashlib.sha256(os.path.abspath(f"{base}/ws/{agent}").encode()).hexdigest()[:32]
    n = int(hashlib.sha256(f"agent:{agent}:explicit:{sid.lower()}:workspace:{place}".encode()).hexdigest()[:20], 16)
    return "oc-" + "".join("0123456789abcdefghijklmnopqrstuvwxyz"[n // 36 ** k % 36] for k in range(15, -1, -1))


def fake_openshell(folder):
    """A stand-in for `openshell sandbox list` and `delete`: a file in boxes/ is a sandbox. Deleting fails while a file `stuck` exists, listing while `down` does."""
    os.makedirs(f"{folder}/boxes")
    with open(f"{folder}/openshell", "w") as f:
        f.write("""#!/bin/sh
cd "$(dirname "$0")/boxes" || exit 9
if [ -e ../down ]; then echo "error: no gateway" >&2; exit 1; fi
if [ "$2" = list ]; then echo "NAME PHASE"; for b in *; do [ -e "$b" ] && echo "$b Ready"; done; exit 0; fi
if [ -e ../stuck ]; then echo "error: refused" >&2; exit 1; fi
rm "$3"
""")
    os.chmod(f"{folder}/openshell", 0o755)
    return f"{folder}/openshell"


class SandboxNames(unittest.TestCase):
    def test_the_names_are_those_of_the_recorded_runs(self):
        """Every sandbox that OpenClaw made for the worker sessions of the published runs has the name that run.py works out beforehand."""
        place, seen = "69f8062acc81d23ac0c90c1957c89b27", 0   # hash of the workspace path of those runs
        for p in glob.glob(os.path.join(run.ROOT, "runs", "S[26]-T*.json")) + glob.glob(os.path.join(run.ROOT, "demo", "TR-*.json")):
            with open(p, encoding="utf-8") as f:
                rec = json.load(f)
            if "turns" not in rec:   # another file of the same run
                continue
            names = {run.sandbox_name("lnworker", t["session"], place) for t in rec["turns"]}
            self.assertEqual(names, set(rec["sandboxes_deleted"]), p)
            seen += len(names)
        self.assertGreaterEqual(seen, 48)
        self.assertIn(plugin_name(run.BASE, "lnworker", "R-lane-Review"), run.own_sandbox("lnworker", "R-lane-Review"))


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(t.cleanup)
        self.dir = t.name
        self.db = os.path.join(t.name, "R.ledger.db")
        self.b = dispatch.Budget(self.db, "R", 100_000, 10_000)
        self.rid = None
        for k in ("LAST_RECORD_S", "HELD_OPEN_S"):          # the readers here are functions: no record is still on its way
            p = mock.patch.object(dispatch, k, 0.2, create=True)
            p.start()
            self.addCleanup(p.stop)

    def stubborn(self):
        """A worker that ignores SIGTERM, and says so with a file up.<pid> once it does."""
        return [sys.executable, "-c", "import os, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                f"open(os.path.join({self.dir!r}, f'up.{{os.getpid()}}'), 'w').close(); time.sleep(60)"]

    def up(self):
        return [f for f in os.listdir(self.dir) if f.startswith("up.")]

    def worker(self, cmd, usage, cap=30_000, **kw):
        self.rid = self.b.admit("lane:research", cap)
        return dispatch.run_worker(cmd, None, usage, cap, self.b, self.rid, poll_s=0.05, **kw)

    def held(self):
        return self.b.outstanding_reserved()

    def orphan(self, body="b.attach(rid, os.getpid())", cap=30_000):
        """A reservation made by a process that has ended without settling it."""
        subprocess.run([sys.executable, "-c", f"import os, sys; sys.path.insert(0, {HERE!r}); import dispatch\n"
                        f"b = dispatch.Budget({self.db!r}, 'R', 100_000, 10_000); rid = b.admit('lane:research', {cap})\n{body}"], check=True, timeout=60)


class WorkerTests(Base):
    def test_unreadable_usage_is_never_booked_as_zero(self):
        def broken():
            raise OSError("no such file")
        for usage in (broken, lambda: None, lambda: 0):
            with self.subTest(usage=usage):
                before = self.b.committed()
                r = self.worker([sys.executable, "-c", "pass"], usage, cap=5_000)
                self.assertEqual(self.b.committed() - before, 15_000)
                self.assertTrue(r["estimated"])
                self.assertEqual(r["used"], 15_000)
        self.assertEqual(self.held(), 0)

    def test_a_zero_is_booked_only_when_the_record_itself_says_so(self):
        zero = lambda: dispatch.Measured(0)
        r = self.worker([sys.executable, "-c", "pass"], zero)
        self.assertEqual((r["used"], r["estimated"], self.b.committed(), self.held()), (0, False, 0, 0))
        self.assertEqual(mcp_server.worker_use(self.b.sessions()), (0, 0))
        for cmd, kw in (([sys.executable, "-c", "raise SystemExit(3)"], {}), (SLEEP, {"timeout_s": 0.5})):   # a request may have been cut off
            before = self.b.committed()
            r = self.worker(cmd, zero, cap=5_000, **kw)
            self.assertEqual((r["used"], r["estimated"], self.b.committed() - before), (15_000, True, 15_000))

    def test_a_reader_that_fails_later_does_not_book_the_partial_count(self):
        n, done = iter([700] * 3), os.path.join(self.dir, "read")

        def usage():  # fails from the 4th reading on; the worker runs until then, however slow the machine is
            try:
                return next(n)
            except StopIteration:
                open(done, "w").close()
                raise
        code = f"import os, time\nend = time.time() + 60\nwhile not os.path.exists({done!r}) and time.time() < end: time.sleep(0.02)"
        r = self.worker([sys.executable, "-c", code], usage, cap=20_000)
        self.assertEqual((r["used"], self.b.committed()), (30_000, 30_000))

    def test_failed_worker_keeps_its_use_and_releases_the_rest(self):
        r = self.worker([sys.executable, "-c", "raise SystemExit(3)"], lambda: 1_234)
        self.assertEqual((r["rc"], r["estimated"], self.b.committed(), self.held()), (3, False, 1_234, 0))

    def test_timeout_of_a_worker_that_ignores_the_signal(self):
        def usage():                                        # the first reading comes before the first look at the clock
            wait_for(self.up)
            return 2_000
        r = self.worker(self.stubborn(), usage, timeout_s=0, kill_grace_s=0.5)
        self.assertEqual((r["error"], self.b.committed(), self.held()), ("timeout", 2_000, 0))
        if os.name != "nt":
            self.assertEqual(r["rc"], -signal.SIGKILL)

    @POSIX
    def test_a_descendant_that_outlives_the_worker_keeps_the_full_charge(self):
        code = ("import os, subprocess, sys, time; p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                f"open(os.path.join({self.dir!r}, f'up.{{p.pid}}'), 'w').close(); time.sleep(60)")

        def usage():
            wait_for(self.up)
            return 500
        r = self.worker([sys.executable, "-c", code], usage, timeout_s=0, kill_grace_s=0.2)
        os.kill(int(self.up()[0][3:]), signal.SIGKILL)      # it was still there: this raises if it was not
        self.assertEqual((r["estimated"], self.b.committed()), (True, 40_000))

    def test_an_estimate_is_never_below_the_use_already_seen(self):
        n = iter([60_000])                                                 # calls in flight went past the 40k reservation
        r = self.worker(SLEEP, lambda: next(n))
        self.assertEqual((r["estimated"], r["used"], self.b.committed()), (True, 60_000, 60_000))

    def test_the_reservation_is_held_until_the_service_is_quiet(self):
        self.b.limit = 200_000
        for ends, want in (("complete", 33_000), ("aborted", 73_000), ("", 113_000)):
            with self.subTest(quiet=ends):
                before, use = self.b.committed(), [30_000]

                def quiet(killed):                                               # a call that was in flight lands now
                    self.assertTrue(killed)
                    self.assertEqual(self.b.committed() - before, 40_000)
                    use.append(33_000)
                    return ends
                r = self.worker(SLEEP, lambda: use[-1], quiet=quiet)
                self.assertEqual((r["quiet"], r["estimated"]), (bool(ends), ends != "complete"))
                self.assertEqual(self.b.committed(), want)

    def test_an_odd_byte_does_not_cost_the_result(self):
        r = self.worker([sys.executable, "-c", "import sys; sys.stderr.buffer.write(b'\\xff\\x81'); print('result')"], lambda: 5)
        self.assertEqual((r["rc"], r["error"], r["stdout"].strip()), (0, None, "result"))

    def test_output_that_cannot_be_collected_is_an_error(self):
        with mock.patch.object(dispatch.subprocess.Popen, "communicate", side_effect=OSError):
            r = self.worker([sys.executable, "-c", "pass"], lambda: 5)
        self.assertIn("output unreadable", r["error"])

    def test_cancel(self):
        on = []
        r = self.worker(SLEEP, lambda: on.append(1) or 900, stop=lambda: bool(on))
        self.assertEqual((r["error"], self.b.committed(), self.held()), ("cancelled", 900, 0))
        self.assertLess(r["seconds"], 15)

    def test_interrupt_ends_the_worker_and_settles(self):
        seen, popen = [], subprocess.Popen

        def start(*a, **k):
            seen.append(popen(*a, **k))
            return seen[-1]

        def usage():
            if len(seen) == 1:
                seen.append(None)
                raise KeyboardInterrupt
            return 0
        with mock.patch.object(dispatch.subprocess, "Popen", start), self.assertRaises(KeyboardInterrupt):
            self.worker(SLEEP, usage)
        self.assertIsNotNone(seen[0].poll(), "the worker must not go on spending")
        self.assertEqual((self.b.committed(), self.held()), (40_000, 0))


class ReconcileTests(Base):
    def test_a_dead_owner_is_settled_in_full_once(self):
        self.orphan()
        self.assertEqual(self.held(), 40_000)
        first = self.b.reconcile()
        self.assertEqual([(d["booked"], d["estimated"]) for d in first], [(40_000, True)])
        self.assertEqual(self.b.reconcile(), [])
        self.assertEqual(self.b.summary(), {"measured": 0, "estimated": 40_000, "reserved": 0})

    def test_measured_use_replaces_the_estimate_later_and_only_grows_after_that(self):
        self.orphan()
        self.b.reconcile(lambda r: 1 / 0)
        for reading, want in ((0, 40_000), (3_000, 3_000), (2_000, 3_000), (3_500, 3_500), (3_500, 3_500)):
            self.b.reconcile(lambda r: reading)
            self.assertEqual(self.b.committed(), want)

    def test_a_measurement_equal_to_the_estimate_ends_the_estimate(self):
        self.orphan()
        self.b.reconcile()
        self.b.reconcile(lambda r: 40_000)
        self.assertEqual(self.b.summary(), {"measured": 40_000, "estimated": 0, "reserved": 0})
        self.assertEqual(self.b.reconcile(lambda r: 40_000), [])

    def test_a_controller_that_died_before_recording_its_worker_is_charged_in_full(self):
        self.orphan("")                                                    # its worker may be running, unseen
        for _ in range(2):
            self.b.reconcile(lambda r: 5)
            self.assertEqual(self.b.committed(), 40_000)

    def test_a_worker_attached_during_the_reading_stops_the_settlement(self):
        self.orphan()
        p = subprocess.Popen(SLEEP)
        try:
            def usage(r):
                self.b.attach(r["rid"], p.pid)
                return 5
            self.assertEqual(self.b.reconcile(usage), [])
        finally:
            p.kill()
            p.wait()
        self.assertEqual(self.held(), 40_000)

    def test_live_owner_and_live_worker_are_left_alone(self):
        self.b.admit("lane:mine", 10_000)
        p = subprocess.Popen(SLEEP)
        try:
            self.orphan(f"b.attach(rid, {p.pid})")
            self.assertEqual(self.b.reconcile(lambda r: 5), [])
        finally:
            p.kill()
            p.wait()
        self.assertEqual([d["label"] for d in self.b.reconcile(lambda r: 5)], ["lane:research"])
        self.assertEqual(self.held(), 20_000)

    def test_a_charge_is_not_lowered_while_the_worker_lives(self):
        rid = self.b.admit("lane:research", 30_000)
        p = subprocess.Popen(SLEEP)
        try:
            self.b.attach(rid, p.pid)
            self.b.settle_unknown(rid)
            for reading, want in ((5, 40_000), (50_000, 50_000), (5, 50_000)):   # more use is booked, less is not believed yet
                self.b.reconcile(lambda r: reading)
                self.assertEqual(self.b.committed(), want)
        finally:
            p.kill()
            p.wait()
        self.b.reconcile(lambda r: 51_000)
        self.assertEqual(self.b.summary(), {"measured": 51_000, "estimated": 0, "reserved": 0})

    def test_a_reading_from_before_the_end_of_the_worker_is_not_final(self):
        rid = self.b.admit("lane:research", 30_000)
        p = subprocess.Popen(SLEEP)
        self.addCleanup(p.kill)
        self.b.attach(rid, p.pid)
        self.b.settle_unknown(rid)

        def usage(r):                                                      # it records more and ends after this was read
            p.kill()
            p.wait()
            return 20
        self.b.reconcile(usage)
        self.assertEqual(self.b.committed(), 40_000)
        self.b.reconcile(lambda r: 60)
        self.assertEqual(self.b.committed(), 60)

    def test_a_use_so_far_only_raises_a_charge(self):
        self.orphan()
        for n, want in ((5, 40_000), (45_000, 45_000)):
            self.b.reconcile(lambda r: ledgerdb.AtLeast(n))
            self.assertEqual(self.b.summary(), {"measured": 0, "estimated": want, "reserved": 0})

    def test_a_reused_process_number_is_not_the_owner(self):
        me = ledgerdb.owner()
        self.assertFalse(ledgerdb.owner_gone(me))
        self.assertTrue(ledgerdb.owner_gone({**me, "started": "1.2"}))
        self.assertFalse(ledgerdb.owner_gone({**me, "started": "1.2", "where": "another machine"}))
        self.assertFalse(ledgerdb.owner_gone({**me, "started": None}))
        for broken in (None, {}, {"pid": "x"}, "text"):
            self.assertFalse(ledgerdb.owner_gone(broken))

    def test_a_reservation_without_an_owner_needs_the_explicit_word(self):
        self.b.admit("orchestrator", 10_000, owned=False)
        self.assertEqual(self.b.reconcile(), [])
        self.assertEqual(len(self.b.reconcile(ownerless=True)), 1)

    def test_late_settle_corrects_and_does_not_double(self):
        for usage, before in ((None, 40_000), (lambda r: 6_000, 6_000)):
            with self.subTest(before=before):
                base = self.b.committed()
                self.orphan()
                rid = self.b.reconcile(usage)[-1]["rid"]
                self.assertEqual(self.b.committed() - base, before)
                self.b.settle(rid, 4_500)
                self.assertEqual(self.b.committed() - base, 4_500)
                with self.assertRaises(ValueError):
                    self.b.settle(rid, 4_500)
                self.assertEqual(self.b.reconcile(lambda r: 9_000), [])    # final
                self.assertEqual(self.b.settle_unknown(rid), 4_500)        # and a late "unknown" does not raise the bill

    def test_two_processes_reconcile_while_others_are_admitted(self):
        for _ in range(2):
            self.orphan(cap=30_000)                                        # 80k of 100k held
        go, done = os.path.join(self.dir, "go"), os.path.join(self.dir, "done")
        rec = (f"import os, sys, time; sys.path.insert(0, {HERE!r}); import dispatch\n"
               f"b = dispatch.Budget({self.db!r}, 'R', 100_000, 10_000)\nprint('ready', flush=True)\nwhile not os.path.exists({go!r}): time.sleep(0.001)\n")
        ps = [subprocess.Popen([sys.executable, "-c", rec + "print(len(b.reconcile(lambda r: 1_000)))"], stdout=subprocess.PIPE, text=True) for _ in range(3)]
        ps += [subprocess.Popen([sys.executable, "-c", rec + f"n = 0\nwhile not os.path.exists({done!r}):\n    try: b.admit('w', 10_000); n += 1\n"
                                 "    except OverflowError: time.sleep(0.02)\n    assert b.committed() <= 100_000\nprint(n)"], stdout=subprocess.PIPE, text=True) for _ in range(2)]
        for p in ps:
            self.addCleanup(p.kill)
            self.assertEqual(p.stdout.readline().strip(), "ready")
        open(go, "w").close()
        try:
            wait_for(lambda: self.b.active() == 4 and self.b.committed() == 82_000, 60)
        finally:
            open(done, "w").close()
        out = [int(p.communicate(timeout=60)[0]) for p in ps]
        self.assertEqual([p.returncode for p in ps], [0] * 5)
        self.assertEqual(sum(out[:3]), 2, "each reservation is settled by exactly one of them")
        self.assertEqual(sum(out[3:]), 4)                                  # 2k + 4 x 20k <= 100k
        rows = self.b._ledger(lambda db: db.execute("SELECT COUNT(*), SUM(usd) FROM events WHERE label='lane:research' AND kind='settle'").fetchone())
        self.assertEqual(rows, (2, 2_000))

    def test_waiting_for_capacity_does_not_wait_for_a_dead_owner(self):
        self.orphan(cap=80_000)
        t0 = time.time()
        with self.assertRaises(OverflowError):
            self.b.admit_wait("w2", 40_000, poll_s=0.05, max_wait_s=20)
        self.assertLess(time.time() - t0, 10)
        with self.assertRaisesRegex(OverflowError, "cancelled"):
            self.b.admit_wait("w2", 40_000, stop=lambda: True)


CONTROLLER = """
import json, os, signal, sys, time
sys.path.insert(0, {here!r})
import dispatch, run
from test_reservations import plugin_name
def quick(f):                      # look often: the worker's end is an event, only the time between two looks is shortened
    return lambda *a, **k: f(*a, **{{**k, "poll_s": 0.2}})
dispatch.run_worker, dispatch.Budget.admit_wait, dispatch.LAST_RECORD_S = quick(dispatch.run_worker), quick(dispatch.Budget.admit_wait), 0.2
run.RUNS, run.PROTOCOL, run.used_percent = {runs!r}, "amend1", lambda: None
run.reset_workspace = lambda *a: {runs!r}
run.accept = lambda ws, lane: dict(lane=lane, ok=True, problems=[])
run.OPENSHELL = {runs!r} + "/openshell"
def turn_cmd(agent, sid, msg):     # the session's sandbox comes up
    open({runs!r} + "/boxes/" + plugin_name(run.BASE, agent, sid), "w").close()
    return {cmd!r}
run.hidden = lambda *a: ({{}}, "")
run.tagged_usage = lambda tag, t0: {usage}
run.OCR = run.STATE = {runs!r}
run.turn_cmd = turn_cmd
open({runs!r} + "/R.pid", "w").write(str(os.getpid()))
run.run("T", "R", ["lane3_auth", "lane4_jobs", "lane6_billing"])
"""


@POSIX
class ControllerTests(Base):
    """The real controller loop in its own session, with fake workers."""

    def setUp(self):
        super().setUp()
        self.tagged_usage = run.tagged_usage
        for k, v in (("RUNS", self.dir), ("OCR", self.dir), ("STATE", self.dir), ("BASE", f"{self.dir}/base"), ("OPENSHELL", fake_openshell(self.dir)),
                     ("OC", ["sh", "-c", f'[ "$2" = call ] && echo "$5" >> {self.dir}/ended', "openclaw"])):
            p = mock.patch.object(run, k, v)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(run, "tagged_usage", lambda tag, t0: 0)
        p.start()
        self.addCleanup(p.stop)

    def controller(self, usage="0", cmd=SLEEP, ready=lambda: True):
        self.b = dispatch.Budget(self.db, "R", 900_000, run.HEADROOM)
        orch = self.b.admit("orchestrator", 50_000)
        if "owned" in dispatch.Budget.admit.__code__.co_varnames:
            self.b.settle(orch, 0)
            orch = self.b.admit("orchestrator", 50_000, owned=False)
        with open(f"{self.dir}/R.meta.json", "w") as f:
            json.dump({"run_id": "R", "t0": time.time(), "budget": 900_000, "lanes": ["lane3_auth"], "orch_rid": orch}, f)
        env = dict(os.environ, LN_LIMIT="900000", LN_WORKER_CAP="200000", LN_HEADROOM=str(run.HEADROOM),
                   LN_BASE=f"{self.dir}/base", LN_WORKERS="lnworker,lnworker2,lnworker3")   # a session needs an agent of its own
        p = subprocess.Popen([sys.executable, "-c", CONTROLLER.format(here=HERE, runs=self.dir, usage=usage, cmd=cmd)], env=env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.end, p)
        threading.Thread(target=p.communicate, daemon=True).start()        # also collects it when it ends
        wait_for(lambda: len(self.sessions("worker")) == 2 and ready(), 60)   # two sessions fit; both workers are recorded
        return p

    def sessions(self, kind="reservation"):
        """(label, details) of the worker sessions, in the order of admission. Which two of the three lanes come first is up to the scheduler."""
        return self.b._ledger(lambda db: [(r[0], json.loads(r[1])) for r in db.execute(
            "SELECT label, extra FROM events WHERE kind=? AND label != 'orchestrator' ORDER BY seq", (kind,))])

    @staticmethod
    def end(p):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def events(self):
        with open(f"{self.dir}/R.progress.jsonl") as f:
            return [json.loads(l) for l in f]

    def test_stop_settles_measured_use_and_releases_the_rest(self):
        self.controller(usage="1234")
        out = mcp_server.t_stop({"run_id": "R"})
        self.assertTrue(out["stopped"])
        self.assertEqual(self.held(), 0)
        orch = 50_000 + run.HEADROOM                                        # its use cannot be read here
        n = len(self.sessions())                                            # the third lane may just have been admitted when the signal came
        self.assertIn(n, (2, 3))
        full = 200_000 + run.HEADROOM                                       # just stopped: a call may still be in flight at the gateway
        self.assertEqual(self.b.committed(), n * full + orch)
        self.assertEqual((out["charged_measured"], out["charged_as_estimate"], out["still_reserved"]), (0, n * full + orch, 0))
        self.assertFalse(os.path.exists(f"{self.dir}/R.json"), "a stopped run must not look finished")
        self.assertEqual(sum(e["event"] == "settled" for e in self.events()), n)
        with mock.patch.object(run, "turn_state", lambda *a: "complete"), mock.patch.object(run, "tagged_usage", lambda tag, t0: 1234):   # later
            r = mcp_server.t_result({"run_id": "R"})
        self.assertEqual((r["done"], r["verified"], r["still_reserved"], r["worker_tokens_settled"]), (False, False, 0, n * 1234))
        mcp_server.t_stop({"run_id": "R"})                                  # again: nothing changes
        self.assertEqual(self.b.committed(), n * 1234 + orch)

    def boxes(self, *add):
        for n in add:
            open(f"{self.dir}/boxes/{n}", "w").close()
        return set(os.listdir(f"{self.dir}/boxes"))

    def test_a_stopped_run_deletes_its_own_sandboxes_only(self):
        self.boxes("older")
        self.controller()
        other = plugin_name(run.BASE, "lnworker", "Q-lane3_auth-research")
        self.assertGreaterEqual(len(self.boxes("somebodys", other)), 5)
        with run.workspaces.run_lock(run.BASE, "Q"):                         # another run is going on
            out = mcp_server.t_stop({"run_id": "R"})
        self.assertEqual(self.boxes(), {"older", "somebodys", other})
        self.assertEqual(len(out["sandboxes_deleted"]), len(self.sessions()))
        self.assertEqual(set(out["sandboxes_left"]), {"somebodys", other})
        self.assertIn("not known to be this run's", out["sandboxes_left"]["somebodys"])

    def test_the_controller_deletes_them_itself_when_it_is_told_to_end(self):
        p = self.controller()
        os.kill(p.pid, signal.SIGTERM)
        wait_for(lambda: p.poll() is not None, 40)
        self.assertEqual((p.returncode, self.boxes()), (143, set()))

    def test_after_a_hard_kill_the_next_call_deletes_them(self):
        for tool in (mcp_server.t_stop, mcp_server.t_result):
            with self.subTest(tool.__name__):
                p = self.controller()
                os.killpg(p.pid, signal.SIGKILL)
                wait_for(lambda: p.poll() is not None)
                mine = self.boxes("somebodys") - {"somebodys"}
                self.assertEqual(len(mine), 2)
                with run.workspaces.run_lock(run.BASE, "r"):                 # OpenClaw's keys ignore case: the other run's have the same names
                    self.assertEqual(set(tool({"run_id": "R"})["sandboxes_left"]), mine | {"somebodys"})
                self.assertEqual(self.boxes(), mine | {"somebodys"})
                self.assertEqual((set(tool({"run_id": "R"})["sandboxes_deleted"]), self.boxes()), (mine, {"somebodys"}))
                with open(f"{self.dir}/ended") as f:                        # and its turns, which the gateway would go on with
                    ended = {json.loads(l)["key"] for l in f}
                self.assertEqual({k.split(":")[-1] for k in ended}, {f"r-{l.replace(':', '-')}".lower() for l, _ in self.sessions()})
                os.remove(f"{self.dir}/ended")
                self.boxes(*mine)                                           # one that could not be ended made its sandbox again
                tool({"run_id": "R"})
                self.assertEqual(self.boxes(), {"somebodys"})
            for f in os.listdir(self.dir):                                  # the second tool gets a new run
                if f.startswith("R.") or f == "base":
                    shutil.rmtree(f"{self.dir}/{f}") if f == "base" else os.remove(f"{self.dir}/{f}")
            os.remove(f"{self.dir}/boxes/somebodys")
            os.remove(f"{self.dir}/ended")                                  # the last call asked again

    def test_a_turn_that_cannot_be_ended_is_named(self):
        p = self.controller()
        os.killpg(p.pid, signal.SIGKILL)
        wait_for(lambda: p.poll() is not None)
        with mock.patch.object(run, "OC", ["/nowhere/openclaw"]):
            out = mcp_server.t_stop({"run_id": "R"})
        self.assertEqual(len(out["sessions_not_ended"]), 2)
        self.assertIn("tell the user", out["sessions_note"])

    def test_a_sandbox_that_cannot_be_deleted_is_named(self):
        p = self.controller()
        os.killpg(p.pid, signal.SIGKILL)
        wait_for(lambda: p.poll() is not None)
        mine = self.boxes()
        for fault, why in (("stuck", "error: refused"), ("down", "not known whether it is still there: error: no gateway")):
            open(f"{self.dir}/{fault}", "w").close()
            out = mcp_server.t_stop({"run_id": "R"})
            self.assertEqual((out["sandboxes_left"], out["sandboxes_deleted"]), ({n: why for n in mine}, []))
            self.assertIn("tell the user", out["sandboxes_note"])
            self.assertEqual(self.events()[-1]["left"], out["sandboxes_left"])
            os.remove(f"{self.dir}/{fault}")
        self.assertEqual(mcp_server.t_stop({"run_id": "R"})["sandboxes_left"], {})
        self.assertEqual(self.boxes(), set())

    def test_sigterm_of_the_controller_alone(self):
        p = self.controller(usage="1234")
        os.kill(p.pid, signal.SIGTERM)
        wait_for(lambda: p.poll() is not None, 40)
        self.assertEqual(p.returncode, 143)
        self.assertEqual(self.b.active(exclude="orchestrator"), 0)

    def test_sigkill_then_stop_measures_or_estimates(self):
        p = self.controller(usage="1234")
        os.kill(p.pid, signal.SIGKILL)
        wait_for(lambda: p.poll() is not None)
        out = mcp_server.t_stop({"run_id": "R"})                            # its workers still run: they keep their reservations
        self.assertEqual(self.b.active(exclude="orchestrator"), 2)
        self.assertEqual(out["reason"], "controller not running")
        os.killpg(p.pid, signal.SIGKILL)
        wait_for(lambda: all(ledgerdb.owner_gone(x["owner"]) for _, x in self.sessions("worker")))
        measured = self.sessions()[0][0].replace(":", "/")
        with mock.patch.object(run, "tagged_usage", lambda tag, t0: 777 if tag.endswith(measured) else 0):
            mcp_server.t_stop({"run_id": "R"})
            self.assertEqual((self.held(), self.b.committed()), (0, 2 * (200_000 + run.HEADROOM) + 50_000 + run.HEADROOM))   # may go on at the gateway
            with mock.patch.object(run, "turn_state", lambda *a: "complete"):   # later
                mcp_server.t_stop({"run_id": "R"})
        self.assertEqual(self.b.committed(), 777 + 200_000 + run.HEADROOM + 50_000 + run.HEADROOM)

    def test_a_controller_that_ignores_the_signal_is_killed_and_settled(self):
        self.controller(cmd=self.stubborn(), ready=lambda: len(self.up()) == 2)
        with mock.patch.object(mcp_server, "STOP_WAIT", 1):
            out = mcp_server.t_stop({"run_id": "R"})
        self.assertTrue(out["stopped"])
        self.assertEqual((self.held(), out["charged_as_estimate"]), (0, 2 * (200_000 + run.HEADROOM) + 50_000 + run.HEADROOM))

    def meta(self, rid, t0, **kw):
        with open(f"{self.dir}/{rid}.meta.json", "w") as f:
            json.dump({"run_id": rid, "t0": t0, "budget": 900_000, "lanes": [], "orch_rid": None, **kw}, f)

    def test_orchestrator_calls_are_charged_to_one_run_or_unknown(self):
        t = int(time.time()) - 5000
        d = f"{self.dir}/agents/{mcp_server.ORCH_AGENT}/agent/codex-home/sessions"
        os.makedirs(d)
        with open(f"{d}/rollout-1.jsonl", "w") as f:
            for i, (ts, n) in enumerate(((t + 10, 100), (t + 1010, 7), (t + 1100, 20))):
                f.write(json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ts)), "payload": {"type": "token_count", "info": {
                    "total_token_usage": {"total_tokens": 1000 + i}, "last_token_usage": {"total_tokens": n}}}}) + "\n")

        def used():
            with open(f"{self.dir}/A.meta.json") as fa, open(f"{self.dir}/B.meta.json") as fb:
                metas = json.load(fa), json.load(fb)
            for m in metas:
                self.b = dispatch.Budget(f"{self.dir}/{m['run_id']}.ledger.db", m["run_id"], 900_000, 0)
                self.b.admit("orchestrator", 1_000, owned=False)
                mcp_server.reconcile(m["run_id"])
                yield self.b.summary()
                os.remove(f"{self.dir}/{m['run_id']}.ledger.db")
        self.meta("A", t)
        self.meta("B", t + 1000)
        with open(f"{d}/rollout-1.jsonl", "a") as f:
            f.write(json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t + 1101)), "payload": {"type": "task_complete"}}) + "\n")
        with open(f"{self.dir}/A.json", "w") as f:
            json.dump({"t1": t + 500}, f)                                   # one after the other: each call has its run
        self.assertEqual([s["measured"] for s in used()], [100, 27])
        with open(f"{self.dir}/A.json", "w") as f:
            json.dump({"t1": t + 1050}, f)                                  # at the same time: nobody can tell
        self.assertEqual([(s["measured"], s["estimated"]) for s in used()], [(0, 1000)] * 2)
        self.meta("B", t + 1000, orch_agent="another")                      # another agent's calls are in other files
        self.assertEqual(mcp_server.orch_usage(t, "A"), 127)

    def rollout(self, agent, *rows):
        d = f"{self.dir}/agents/{agent}/agent/codex-home/sessions"
        os.makedirs(d, exist_ok=True)
        with open(f"{d}/rollout-1.jsonl", "w") as f:
            for i, (at, kind, x) in enumerate(rows):
                p = {"type": kind}
                if kind == "token_count":
                    p["info"] = {"total_token_usage": {"total_tokens": 1000 + i}, "last_token_usage": {"total_tokens": x}}
                elif x:
                    p["message"] = x
                frac = "" if isinstance(at, int) else f".{round(at % 1 * 1000):03d}"
                f.write(json.dumps({"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(int(at))) + frac + "Z", "payload": p}) + "\n")

    def test_silence_is_not_the_end_of_a_turn(self):
        self.orphan("b.attach(rid, os.getpid())")
        t, tag = time.time() + 0.001, "[RUNTAG R/lane/research]"
        rows = [(t, "task_started", None), (t, "user_message", tag), (t, "token_count", 5_000)]
        for more, want in (([], 40_000), ([(t, "turn_aborted", None)], 40_000), ([(t, "token_count", 2_000), (t, "task_complete", None)], 7_000)):
            with self.subTest(more=more):
                self.rollout("lnworker", *rows, *more)
                with mock.patch.object(run, "tagged_usage", self.tagged_usage), mock.patch.object(run, "is_quiet", lambda *a: True), \
                        mock.patch.object(run, "now", lambda: time.time() + 600):
                    for _ in range(2):
                        run.reconcile("R")
                self.assertEqual(self.b.committed(), want)

    def test_the_workspace_of_an_open_turn_is_not_free(self):
        t = time.time() - 500
        for end, want in ((None, False), ("task_complete", True), ("turn_aborted", True)):
            self.rollout("lnworker", (t, "task_started", None), (t, "user_message", "x"), *([(t, end, None)] if end else []))
            f = f"{self.dir}/agents/lnworker/agent/codex-home/sessions/rollout-1.jsonl"
            os.utime(f, (t, t))
            self.assertEqual(run.is_quiet("lnworker"), want, end)

    def test_the_orchestrators_charge_stays_open_until_its_turn_is_complete(self):
        t = time.time() - 100 + 0.001
        self.b = dispatch.Budget(self.db, "R", 900_000, 0)
        self.meta("R", t, orch_rid=self.b.admit("orchestrator", 1_000, owned=False))
        with open(f"{self.dir}/R.json", "w") as f:
            json.dump({"t1": t + 1, "wall_s": 1, "checks": [], "calls": []}, f)
        turn = [(t - 5, "task_started", None), (t - 5, "user_message", "go"), (t + 2, "token_count", 100)]
        for more, want in (([], 1_000), ([(t + 3, "token_count", 50), (t + 4, "task_complete", None)], 150),
                           ([(t + 3, "token_count", 50), (t + 4, "task_complete", None), (t + 5, "task_started", None), (t + 6, "token_count", 30), (t + 7, "task_complete", None)], 180)):
            self.rollout(mcp_server.ORCH_AGENT, *turn, *more)
            r = mcp_server.t_result({"run_id": "R"})["receipt"]
            self.assertEqual((self.b.committed(), r["orchestrator_charge"][:8]), (want, "measured" if more else "estimate"))

    def test_a_call_just_before_the_next_run_is_not_that_runs(self):
        t = int(time.time()) - 5000
        self.meta("A", t)
        self.meta("B", t + 10)
        with open(f"{self.dir}/A.json", "w") as f:
            json.dump({"t1": t + 5}, f)
        for at, want in ((t + 9.5, (7, None)), (t + 10.5, (None, 7)), (t + 9, (7, None))):
            self.rollout(mcp_server.ORCH_AGENT, (at, "token_count", 7))
            self.assertEqual((mcp_server.orch_usage(t, "A"), mcp_server.orch_usage(t + 10, "B")), want)
        self.meta("B", t + 9.4)
        self.rollout(mcp_server.ORCH_AGENT, (t + 9, "token_count", 7))      # recorded without a fraction: either run's
        self.assertEqual((mcp_server.orch_usage(t, "A"), mcp_server.orch_usage(t + 9.4, "B")), (None, None))

    def test_a_session_without_a_receipt_is_in_the_report(self):
        self.orphan('b.attach(rid, os.getpid()); b.settle_unknown(rid)')    # killed after the booking, before the progress line
        self.meta("R", 0)
        with mock.patch.object(run, "tagged_usage", lambda tag, t0: 777), mock.patch.object(run, "turn_state", lambda *a: "complete", create=True):
            for _ in range(2):
                r = mcp_server.t_result({"run_id": "R"})
        self.assertEqual((r["worker_tokens_settled"], r["worker_sessions_usage_unknown"]), (777, 0))

    def test_a_server_that_dies_while_starting_leaves_a_run_that_can_be_settled(self):
        real = mcp_server.ledger

        def dies(*a):
            b = real(*a)
            admit = b.admit

            def then_die(*x, **k):
                admit(*x, **k)
                raise SystemExit
            b.admit = then_die
            return b
        with mock.patch.object(mcp_server, "ledger", dies), mock.patch.object(mcp_server.subprocess, "run"), self.assertRaises(SystemExit):
            mcp_server.t_start({"run_id": "R", "budget_tokens": 900_000})
        self.b = real("R", 900_000)
        self.assertEqual(self.held(), mcp_server.ORCH_ALLOWANCE)
        self.assertEqual(mcp_server.reconcile("R"), [], "it may just be starting")
        with mock.patch.object(mcp_server.time, "time", lambda now=time.time(): now + 3600):
            self.assertEqual(mcp_server.reconcile("R"), [], "its starter lives and may only be slow")
            with mock.patch.object(ledgerdb, "owner_gone", lambda o: True):
                self.assertEqual(len(mcp_server.reconcile("R")), 1)
        self.assertEqual((self.held(), self.b.committed()), (0, mcp_server.ORCH_ALLOWANCE))

    def test_a_system_that_cannot_run_a_controller_reserves_nothing(self):
        with mock.patch.object(shutil, "which", return_value=None), mock.patch.object(mcp_server.subprocess, "run", side_effect=FileNotFoundError):
            out = mcp_server.t_start({"run_id": "R", "budget_tokens": 900_000})
        self.assertIn("setsid", out["error"])
        self.assertFalse([f for f in os.listdir(self.dir) if f.startswith("R.") and "ledger" not in f])
        self.assertEqual(self.held(), 0)
        with mock.patch.object(mcp_server, "controller_alive", lambda r: True), mock.patch.object(os, "killpg"), mock.patch.object(os, "getpgid"):
            del os.killpg, os.getpgid                                       # as on Windows
            self.assertFalse(mcp_server.t_stop({"run_id": "R"})["stopped"])

    def test_a_reused_number_in_the_pid_file_is_never_signalled(self):
        with open(f"{self.dir}/R.pid", "w") as f:
            f.write(f"{os.getpid()} 1")
        with mock.patch.object(os, "killpg") as kill:
            self.assertFalse(mcp_server.t_stop({"run_id": "R"})["stopped"])
        kill.assert_not_called()


if __name__ == "__main__":
    unittest.main()
