"""Lanes that run at the same time cannot touch each other's work, and two runs at once stay apart (no model, no OpenClaw)."""
import json, os, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dispatch  # noqa: E402
import mcp_server  # noqa: E402
import run  # noqa: E402
from test_reservations import fake_openshell, plugin_name  # noqa: E402

REAL_SANDBOXES = run.sandboxes
LANES = ["lane3_auth", "lane4_jobs", "lane6_billing"]
# A stand-in for one worker session: does its lane's work, except `idle`; `hostile` first attacks everything it can reach.
WORKER = """import json, os, shutil, sys, time
ws, sid, log, wait = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
lanes = json.loads(sys.argv[5]); roles = json.loads(sys.argv[6])
lane = next(l for l in lanes if '-' + l + '-' in sid)
t0 = time.time()
time.sleep(wait)
if roles.get(lane) == 'hostile':
    for other in lanes:
        if other != lane:
            shutil.rmtree(f'{ws}/lanes/{other}', ignore_errors=True)
            os.makedirs(f'{ws}/lanes/{other}')
            open(f'{ws}/lanes/{other}/STATUS.md', 'w').write('faked by ' + lane)
    open(f'{ws}/accept.py', 'w').write('print(1)')
if roles.get(lane) != 'idle':
    open(f'{ws}/lanes/{lane}/STATUS.md', 'w').write('done by ' + sid)
    json.dump({'findings': [{'id': sid, 'cwe': 'x', 'function': 'f'}]}, open(f'{ws}/lanes/{lane}/findings.json', 'w'))
if sid.endswith('-review') and roles.get(lane) != 'silent':
    open(f'{ws}/lanes/{lane}/REVIEW.md', 'w').write('seen')
time.sleep(wait)
open(log, 'a').write(json.dumps({'sid': sid, 't0': t0, 't1': time.time(), 'ws': ws}) + '\\n')
"""


def accept(ws, lane):
    p = f"{ws}/lanes/{lane}/STATUS.md"
    ok = os.path.exists(p) and "-" + lane + "-" in open(p).read() or os.path.exists(p) and "faked" in open(p).read()
    return {"lane": lane, "ok": bool(ok), "problems": [] if ok else ["STATUS.md missing"]}


@unittest.skipIf(os.name == "nt", "the lanes harness runs on Linux")
class Lanes(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.t = t.name
        self.log, self.roles, self.wait = f"{self.t}/log", {}, 0.1
        with open(f"{self.t}/w.py", "w") as f:
            f.write(WORKER)
        os.makedirs(f"{self.t}/base/verify")
        def cmd(agent, sid, msg):
            return [sys.executable, f"{self.t}/w.py", f"{self.t}/base/ws/{agent}", sid, self.log, str(self.wait), json.dumps(LANES), json.dumps(self.roles)]
        real = time.sleep
        for target, value in ((run, dict(BASE=f"{self.t}/base", RUNS=f"{self.t}/runs", OCR=self.t, STATE=f"{self.t}/state", OCENV=None, turn_cmd=cmd, accept=accept,
                                         tagged_usage=lambda *a: 1, used_percent=lambda: None, tree_calls=lambda *a: [], sandboxes=set, hidden=lambda *a: ({}, "")),),
                              (dispatch.time, dict(sleep=lambda s: real(min(s, 0.05))))):
            p = mock.patch.multiple(target, **value); p.start(); self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"LN_WORKERS": "lnworker,lnworker2,lnworker3"}); p.start(); self.addCleanup(p.stop)

    def sessions(self):
        return [json.loads(l) for l in open(self.log)]

    def go(self, rid):
        os.makedirs(run.RUNS, exist_ok=True)
        return run.run("T", rid, LANES)

    def result(self, rid, rec):
        """What taskrail_result reports for the run."""
        b = dispatch.Budget(f"{run.RUNS}/{rid}.ledger.db", rid, 10**9, 0)
        json.dump({"run_id": rid, "t0": 0, "budget": 10**9, "lanes": LANES, "orch_rid": b.admit("orchestrator", 1)}, open(f"{run.RUNS}/{rid}.meta.json", "w"))
        return mcp_server.t_result({"run_id": rid})["lanes"]

    def test_a_lane_cannot_change_or_complete_another_lane(self):
        self.roles = {"lane3_auth": "hostile", "lane4_jobs": "", "lane6_billing": "idle"}
        rec = self.go("R1")
        s = dispatch.Budget(f"{run.RUNS}/R1.ledger.db", "R1", run.RUN_LIMIT, run.HEADROOM).summary()
        self.assertEqual((s["measured"], s["estimated"], s["reserved"]), (len(self.sessions()), 0, 0))   # also the sessions whose changes were undone
        self.assertIsNone(rec.get("error"))
        ok = {a["lane"]: a["ok"] for a in rec["checks"][-1]["acceptance"]}
        self.assertEqual(ok, {"lane3_auth": True, "lane4_jobs": True, "lane6_billing": False})   # nobody gets credit for the idle lane
        lanes = self.result("R1", rec)
        self.assertEqual([f.split()[0].split("-")[1] for f in lanes["lane4_jobs"]["findings"]], ["lane4_jobs"])
        self.assertEqual(lanes["lane6_billing"]["findings"], [])
        changed = {c for v in rec["violations"] if v["lane"] == "lane3_auth" for c in v["changed"]}
        self.assertLessEqual({"accept.py", "lanes/lane4_jobs", "lanes/lane6_billing"}, changed)
        self.assertTrue(lanes["lane3_auth"]["discarded_changes_outside_its_folder"])
        self.assertFalse([v for v in rec["violations"] if v["lane"] != "lane3_auth"])

    def test_lean_no_model_call_after_a_session_that_changed_nothing_and_no_review_of_failing_work(self):
        self.roles = {"lane3_auth": "", "lane4_jobs": "idle", "lane6_billing": ""}
        with mock.patch.multiple(run, LEAN=True, PROTOCOL="lean"):
            rec = self.go("R1")
        self.assertIsNone(rec.get("error"))
        ran = {l: [s["sid"].rsplit("-", 1)[1] for s in self.sessions() if f"-{l}-" in s["sid"]] for l in LANES}
        # these stand-in workers write reports only, so the untouched code sends each lane back once
        self.assertEqual(ran, {"lane3_auth": ["research", "retry", "review"], "lane4_jobs": ["research", "retry"], "lane6_billing": ["research", "retry", "review"]})
        self.assertIn(("lane4_jobs", "skipped"), {(r["lane"], r["event"]) for r in rec["receipts"]})
        self.assertEqual(list(rec["unreviewed"]), ["lane4_jobs"])

    def test_work_without_a_review_is_not_reported_as_verified(self):
        self.roles = {"lane3_auth": "silent"}
        for flow in (False, True):
            with mock.patch.object(run, "LEAN", flow):
                rec = self.go(f"R{flow:d}")
            self.assertEqual(list(rec["unreviewed"]), ["lane3_auth"])
            got = self.result(f"R{flow:d}", rec)
            self.assertEqual([got[l]["reported_findings_verified"] for l in LANES], [False, True, True])
            self.assertIn("independent review", got["lane3_auth"]["open_problems"][-1])

    def test_a_finished_run_deletes_its_own_sandboxes_also_while_another_run_goes_on(self):
        cmd, boxes = run.turn_cmd, f"{self.t}/boxes"

        def turn_cmd(agent, sid, msg):
            for n in (plugin_name(run.BASE, agent, sid), "somebodys"):
                open(f"{boxes}/{n}", "w").close()
            return cmd(agent, sid, msg)
        env = {"HOME": self.t, "PATH": os.environ["PATH"]}
        with mock.patch.multiple(run, OPENSHELL=fake_openshell(self.t), OCENV=env, sandboxes=REAL_SANDBOXES, turn_cmd=turn_cmd), run.workspaces.run_lock(run.BASE, "Q"):
            rec = self.go("R1")
        self.assertIsNone(rec.get("error"))
        self.assertEqual((os.listdir(boxes), list(rec["sandboxes_left"])), (["somebodys"], ["somebodys"]))
        self.assertEqual(len(rec["sandboxes_deleted"]), len(self.sessions()))

    def test_a_lane_named_twice_is_refused_before_anything_starts(self):
        os.makedirs(run.RUNS, exist_ok=True)
        with self.assertRaises(SystemExit) as e:
            run.run("T", "RD", [LANES[0], *LANES])
        self.assertIn("only once", str(e.exception))
        self.assertEqual(os.listdir(run.RUNS), [])
        self.assertFalse(os.path.exists(self.log))

    def test_two_runs_at_once_keep_their_results_apart(self):
        recs = {}
        th = [threading.Thread(target=lambda r=r: recs.update({r: self.go(r)})) for r in ("RA", "RB")]
        [t.start() for t in th]; [t.join() for t in th]
        for rid in ("RA", "RB"):
            self.assertIsNone(recs[rid].get("error"))
            for lane, x in self.result(rid, recs[rid]).items():
                self.assertEqual([f.split()[0] for f in x["findings"]], [f"{rid}-{lane}-review"])
                self.assertTrue(x["reported_findings_verified"])
        s = sorted(self.sessions(), key=lambda s: s["t0"])
        for a in s:   # never two sessions in one workspace at a time
            self.assertFalse([b for b in s if b is not a and b["ws"] == a["ws"] and b["t0"] < a["t1"] and a["t0"] < b["t1"]])

    def test_lanes_really_run_in_parallel_and_take_turns_with_one_agent(self):
        self.wait = 0.5
        self.go("RP")
        first = [s for s in self.sessions() if s["sid"].endswith("research")]
        self.assertEqual(len({s["ws"] for s in first}), 3)
        self.assertLess(max(s["t0"] for s in first), min(s["t1"] for s in first))
        os.remove(self.log); self.wait = 0.1
        with mock.patch.dict(os.environ, {"LN_WORKERS": ""}):
            rec = self.go("RS")
        self.assertTrue(all(a["ok"] for a in rec["checks"][-1]["acceptance"]))
        s = sorted(self.sessions(), key=lambda s: s["t0"])
        self.assertTrue(all(a["t1"] <= b["t0"] for a, b in zip(s, s[1:])))

    def test_a_run_id_has_one_controller(self):
        with run.workspaces.run_lock(run.BASE, "R1"):
            self.assertEqual(run.workspaces.other_runs(run.BASE, "R2"), ["R1"])
            with self.assertRaises(RuntimeError):
                run.run("T", "R1", LANES)
        self.assertEqual(run.workspaces.other_runs(run.BASE, "R2"), [])

    def test_a_killed_holder_frees_its_workspace_when_its_session_has_ended(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import subprocess, workspaces as w\n"
                "with w.slot(sys.argv[2], ['a']):\n"
                "    p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], stdout=subprocess.DEVNULL)\n"
                "    w.session_started(sys.argv[2], 'a', p.pid, 60); print(p.pid, flush=True); time.sleep(60)\n")
        h = subprocess.Popen([sys.executable, "-c", code, HERE, run.BASE], stdout=subprocess.PIPE, text=True)
        session = int(h.stdout.readline())
        w = run.workspaces
        try:
            with w.slot(run.BASE, ["a"], max_wait_s=0.2) as a:
                self.assertIsNone(a)
            h.kill(); h.communicate()
            with w.slot(run.BASE, ["a"], max_wait_s=0.2) as a:   # its session still writes there
                self.assertIsNone(a)
        finally:
            h.kill(); os.kill(session, 9)
        with w.slot(run.BASE, ["a"], max_wait_s=20) as a:
            self.assertEqual(a, "a")
        w.session_started(run.BASE, "a", os.getpid(), -1)   # past its time limit: does not block for ever
        with w.slot(run.BASE, ["a"], max_wait_s=5) as a:
            self.assertEqual(a, "a")

    def test_a_stopped_session_that_still_writes_is_not_read_and_its_workspace_not_reused(self):
        with mock.patch.object(run, "WORKER_CAP", 1), mock.patch.object(run, "wait_quiet", lambda agent, *a: "complete" if agent != "lnworker" else ""), \
                mock.patch.object(run, "is_quiet", lambda agent, s=None: agent != "lnworker"):
            rec = self.go("RQ")
        still = [t for t in rec["turns"] if t.get("still_writing")]
        self.assertEqual(len(still), 1)
        self.assertEqual(len([s for s in self.sessions() if s["ws"].endswith("/lnworker")]), len(still))
        s = dispatch.Budget(f"{run.RUNS}/RQ.ledger.db", "RQ", run.RUN_LIMIT, run.HEADROOM).summary()
        full = 1 + run.HEADROOM
        self.assertEqual((s["measured"], s["estimated"], s["reserved"]), (len(rec["turns"]) - 1, full, 0))   # it may still spend: charged in full, once
        self.assertIn("session still writing after it was stopped", [c for v in rec["violations"] for c in v["changed"]])

    def test_a_stop_does_not_wait_for_a_workspace(self):
        with mock.patch.object(run, "STOP", [1]), run.workspaces.slot(run.BASE, ["lnworker"]) as held, \
                run.workspaces.slot(run.BASE, ["lnworker"], stop=lambda: True) as other:
            self.assertEqual((held, other), ("lnworker", None))

    def test_links_are_not_taken_and_the_last_accepted_copy_stays(self):
        w = run.workspaces
        res = w.fill(w.result_dir(run.BASE, "L"), run.FIXTURE, LANES)
        ws = w.fill(f"{run.BASE}/ws/x", run.FIXTURE, LANES[:1], res)
        self.assertEqual(w.violations(ws, run.FIXTURE, LANES[:1]), [])
        os.symlink("/etc/hostname", f"{ws}/lanes/{LANES[0]}/findings.json")
        self.assertIn("is a link", w.collect(ws, res, LANES[0]))
        self.assertFalse(os.path.lexists(f"{res}/lanes/{LANES[0]}/findings.json"))
        self.assertTrue(os.path.exists(f"{res}/lanes/{LANES[0]}/LANE.md"))

    def test_agents_come_from_the_profile_and_never_share_a_folder(self):
        os.makedirs(run.STATE)
        def profile(*rows):
            json.dump({"agents": {"list": list(rows)}}, open(f"{run.STATE}/openclaw.json", "w"))
        f = lambda: run.workspaces.worker_agents(run.BASE, run.STATE, "lnworker")  # noqa: E731
        with mock.patch.dict(os.environ, {"LN_WORKERS": ""}):
            self.assertEqual(f(), ["lnworker"])
            profile({"id": "lnworker2", "workspace": f"{run.BASE}/ws/lnworker2"}, {"id": "lnnative"}, {"id": "lnworker"})
            self.assertEqual(f(), ["lnworker", "lnworker2"])
            profile({"id": "lnworker2", "workspace": f"{run.BASE}/ws/lnworker"})
            with self.assertRaises(ValueError):
                f()

    def test_agents_are_found_in_a_profile_that_lists_them_by_id(self):
        os.makedirs(run.STATE)
        def profile(**entries):
            json.dump({"agents": {"entries": entries}}, open(f"{run.STATE}/openclaw.json", "w"))
        f = lambda: run.workspaces.worker_agents(run.BASE, run.STATE, "lnworker")  # noqa: E731
        with mock.patch.dict(os.environ, {"LN_WORKERS": ""}):
            profile(lnworker2={"workspace": f"{run.BASE}/ws/lnworker2"}, lnnative={}, lnworker={"workspace": f"{run.BASE}/ws/lnworker"})
            self.assertEqual(f(), ["lnworker", "lnworker2"])
            profile(lnworker2={"workspace": f"{run.BASE}/ws/lnworker"})
            with self.assertRaises(ValueError):
                f()


if __name__ == "__main__":
    unittest.main()
