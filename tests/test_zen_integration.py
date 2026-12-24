"""Optional Zen integration (TaskRail side).

Unit tests always run: Zen's subprocess is replaced by canned responses, so they cover validation, opt-out, caching,
trust checks and limit arithmetic deterministically.

End-to-end tests run TaskRail's production paths (`taskrail run`, `taskrail capacity`, `taskrail allowance`) against a
REAL, separately installed Zen. They are skipped unless the environment provides it:
  TASKRAIL_TEST_ZEN_DIR    directory holding a compatible `zen` / `zen.exe` (e.g. a venv's Scripts or bin dir)
  TASKRAIL_TEST_OLD_ZEN    optional: path to an incompatible Zen executable
  TASKRAIL_TEST_TASKRAIL_PY optional: python of a venv where the TaskRail wheel is installed (default: this checkout)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from taskrail import zen

REPO_ROOT = Path(__file__).resolve().parents[1]
FIT = {"schema_version": 1, "advisory": True, "decision": "fit", "workers_fit": 1, "requested": 1, "estimate_mib": 1024,
       "free_mib": 9000, "free_cores": 6.0, "reasons": [], "warnings": []}


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        patcher = mock.patch.dict(os.environ, {"TASKRAIL_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for k in ("TASKRAIL_ZEN", "TASKRAIL_ZEN_PATH", "TASKRAIL_ZEN_MIB", "TASKRAIL_ZEN_CORES"):
            os.environ.pop(k, None)


def disc(**kw):
    return {"found": True, "compatible": True, "path": "/opt/zen/bin/zen", "version": "0.2.0rc2", "ms": 1.0, "cached": True, **kw}


class Unit(Isolated):
    def test_versions(self):
        self.assertTrue(zen.compatible(zen.parse_version("0.2.0rc2")))
        self.assertTrue(zen.compatible(zen.parse_version("zen 0.2.0")))
        self.assertTrue(zen.compatible(zen.parse_version("0.3.1")))
        for bad in ("0.2.0rc1", "0.1.9", "1.0.0", "0.2.0rc2.dev0", "", "garbage"):
            self.assertFalse(zen.compatible(zen.parse_version(bad)), bad)

    def test_opt_out_never_runs_anything(self):
        os.environ["TASKRAIL_ZEN"] = "off"
        with mock.patch.object(zen, "_bounded", side_effect=AssertionError("ran")), mock.patch.object(zen, "_candidates", side_effect=AssertionError("searched")):
            r = zen.check(workers=2)
        self.assertEqual((r["invoked"], r["available"], r["discovered"]), (False, False, False))

    def test_valid_fit_and_cache(self):
        calls = []
        def fake(argv, timeout=zen.PROBE_TIMEOUT_S):
            calls.append(argv)
            return 0, json.dumps(FIT), 12.0
        with mock.patch.object(zen, "discover", return_value=disc()), mock.patch.object(zen, "_bounded", side_effect=fake):
            a = zen.check(workers=1, mib=1024)
            b = zen.check(workers=1, mib=1024)
        self.assertEqual((a["available"], a["decision"], a["workers_fit"]), (True, "fit", 1))
        self.assertEqual(len(calls), 1, "second check within the TTL must come from the cache (no redundant sampling)")
        self.assertTrue(b["check_cached"])
        self.assertEqual(calls[0][1:], ["check", "--mib", "1024", "--cores", "1.0", "--workers", "1", "--json"])
        with mock.patch.object(zen, "discover", return_value=disc()), mock.patch.object(zen, "_bounded", side_effect=fake):
            zen.check(workers=1, mib=1024, pool_mib=512, use_cache=False)
        self.assertEqual(calls[-1][1:], ["check", "--mib", "1024", "--cores", "1.0", "--workers", "1", "--pool-mib", "512", "--json"])

    def test_stale_check_cache_is_not_reused(self):
        n = []
        with mock.patch.object(zen, "discover", return_value=disc()), \
             mock.patch.object(zen, "_bounded", side_effect=lambda *a, **k: (n.append(1), (0, json.dumps(FIT), 5.0))[1]):
            zen.check(workers=1, mib=1024)
            with mock.patch.object(zen.time, "time", return_value=time.time() + zen.CHECK_TTL_S + 1):
                zen.check(workers=1, mib=1024)
        self.assertEqual(len(n), 2)

    def test_invalid_responses_are_unavailable_never_a_fit(self):
        bad = [
            (0, "not json"),
            (0, json.dumps({**FIT, "schema_version": 2})),
            (0, json.dumps({**FIT, "advisory": False})),
            (0, json.dumps({**FIT, "workers_fit": 5})),            # more than requested
            (75, json.dumps(FIT)),                                  # exit code disagrees with decision
            (0, json.dumps({**FIT, "decision": "wait"})),           # decision disagrees with workers_fit
            (0, json.dumps({**FIT, "estimate_mib": 10})),           # smaller than asked
            (0, json.dumps([FIT])),
            (0, None),                                              # output over the cap
        ]
        for rc, out in bad:
            with self.subTest(out=str(out)[:40]), mock.patch.object(zen, "discover", return_value=disc()), \
                 mock.patch.object(zen, "_bounded", return_value=(rc, out, 3.0)):
                r = zen.check(workers=1, mib=1024, use_cache=False)
                self.assertFalse(r["available"], r)
                self.assertNotIn("workers_fit", r)

    def test_timeout_and_start_failure(self):
        for exc in (subprocess.TimeoutExpired("zen", 5), OSError("gone")):
            with mock.patch.object(zen, "discover", return_value=disc()), mock.patch.object(zen, "_bounded", side_effect=exc):
                r = zen.check(use_cache=False)
            self.assertEqual((r["invoked"], r["available"]), (True, False))

    def test_incompatible_discovery_means_no_check(self):
        with mock.patch.object(zen, "discover", return_value=disc(compatible=False, reason="too old")), \
             mock.patch.object(zen, "_bounded", side_effect=AssertionError("must not run check")):
            r = zen.check()
        self.assertEqual((r["invoked"], r["available"], r["reason"]), (False, False, "too old"))

    def test_trust_rules(self):
        # independent of where the suite is launched from (a launch cwd that is itself a project refuses everything below it)
        clean = Path(self.tmp.name) / "clean-cwd"
        clean.mkdir()
        old_cwd = os.getcwd()
        os.chdir(clean)
        self.addCleanup(os.chdir, old_cwd)
        ws = Path(self.tmp.name) / "ws"
        ws.mkdir()
        name = "zen.exe" if os.name == "nt" else "zen"
        planted = ws / name
        planted.write_bytes(b"x")
        if os.name != "nt":
            planted.chmod(0o755)
        self.assertFalse(zen.trusted(planted, workspace=ws)[0], "a workspace executable must never be trusted")
        self.assertFalse(zen.trusted(name)[0], "relative paths are refused")
        # regression (found on Linux): running from an ancestor directory such as $HOME must not refuse every install,
        # but a project directory or the current directory itself stays untrusted
        home_like = Path(self.tmp.name) / "home"
        (home_like / ".local" / "bin").mkdir(parents=True)
        inst = home_like / ".local" / "bin" / name
        inst.write_bytes(b"x")
        here = home_like / name
        here.write_bytes(b"x")
        if os.name != "nt":
            inst.chmod(0o755); here.chmod(0o755)
        old = os.getcwd()
        try:
            os.chdir(home_like)
            self.assertTrue(zen.trusted(inst)[0], zen.trusted(inst)[1])
            self.assertFalse(zen.trusted(here)[0], "a file directly in the current directory is refused")
            (home_like / ".git").mkdir()
            self.assertFalse(zen.trusted(inst)[0], "anything under a project cwd is refused")
        finally:
            os.chdir(old)
        outside = Path(self.tmp.name) / "bin"
        outside.mkdir()
        good = outside / name
        good.write_bytes(b"x")
        if os.name == "nt":
            self.assertTrue(zen.trusted(good, workspace=ws)[0])
            shim = outside / "zen.cmd"
            shim.write_text("@echo off", encoding="utf-8")
            self.assertFalse(zen.trusted(shim, workspace=ws)[0], ".cmd shims are refused on Windows")
        else:
            good.chmod(0o755)
            self.assertTrue(zen.trusted(good, workspace=ws)[0])
            good.chmod(0o757)
            self.assertFalse(zen.trusted(good, workspace=ws)[0], "world-writable is refused")

    def test_relative_and_cwd_path_entries_are_not_searched(self):
        d = Path(self.tmp.name) / "cwdbin"
        d.mkdir()
        (d / ("zen.exe" if os.name == "nt" else "zen")).write_bytes(b"x")
        old = os.getcwd()
        os.chdir(d)
        try:
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([".", "bin", str(d)])}):
                r = zen.discover()
        finally:
            os.chdir(old)
        self.assertFalse(r["compatible"])
        self.assertIn("untrusted location", r["reason"])

    def test_combine_takes_the_lowest_supported_limit(self):
        hw = {"available": True, "workers_fit": 2}
        self.assertEqual(zen.combine(6, hw, 8)["recommended"], 2)
        self.assertEqual(zen.combine(1, hw, 8)["limited_by"], ["economic"])
        c = zen.combine(None, {"available": False}, 4)
        self.assertEqual((c["recommended"], c["unknown"]), (4, ["economic", "hardware"]))
        self.assertEqual(zen.combine(0, hw, 3)["recommended"], 0)

    def test_economic_allowance_never_invents(self):
        a = zen.economic_allowance({"id": "t", "execution": {"budget": {"max_tokens": 1000}, "tokens_used": 400, "state": "checkpointed"}})
        self.assertEqual((a["authorized"], a["recorded"], a["reserved"], a["remaining"]), (1000, 400, 0, 600))
        self.assertIsNone(a["usd"]["remaining"])
        self.assertLessEqual(a["expires"] - a["issued"], 60)
        b = zen.economic_allowance({"id": "t", "execution": {"budget": {}, "state": "draft"}})
        self.assertIsNone(b["remaining"])
        self.assertTrue(any(u.startswith("authorized") for u in b["unknown"]))
        c = zen.economic_allowance({"id": "t", "execution": {"budget": {"max_tokens": 10}, "tokens_used": 1, "state": "running"}})
        self.assertIsNone(c["remaining"])
        self.assertIsNone(c["reserved"])


ZEN_DIR = os.environ.get("TASKRAIL_TEST_ZEN_DIR")
OLD_ZEN = os.environ.get("TASKRAIL_TEST_OLD_ZEN")
TR_PY = os.environ.get("TASKRAIL_TEST_TASKRAIL_PY") or sys.executable


@unittest.skipUnless(ZEN_DIR, "set TASKRAIL_TEST_ZEN_DIR to a directory with a real, compatible zen install")
class EndToEnd(unittest.TestCase):
    """Production paths, real Zen. Every scenario reads the run receipt TaskRail wrote."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name).resolve() / "ws"
        self.ws.mkdir()
        (self.ws / "notes.md").write_text("context\n", encoding="utf-8")
        base_path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                                    if p and not (Path(p) / ("zen.exe" if os.name == "nt" else "zen")).exists())
        self.env = {**os.environ, "TASKRAIL_HOME": str(Path(self.tmp.name) / "home"), "PATH": base_path}
        for k in ("TASKRAIL_ZEN", "TASKRAIL_ZEN_PATH"):
            self.env.pop(k, None)
        if TR_PY == sys.executable:
            self.env["PYTHONPATH"] = str(REPO_ROOT)
        self.cli("init", "--name", "zen-e2e")
        py = sys.executable.replace("\\", "/")
        self.cli("new", "zen e2e", "--agent-command", f'"{py}" -c "print(sum(range(100000)))"', "--max-tokens", "5000", "--max-minutes", "2")
        self.cli("context", "--repo", str(self.ws), "--max-file-bytes", "10000")

    def cli(self, *args, env=None, check=True):
        p = subprocess.run([TR_PY, "-m", "taskrail.cli", *args], cwd=self.ws, env=env or self.env, text=True, capture_output=True, timeout=300)
        if check and p.returncode != 0:
            self.fail(f"taskrail {' '.join(args)} -> {p.returncode}\n{p.stdout}\n{p.stderr}")
        return p

    def with_zen(self, **extra):
        return {**self.env, "PATH": ZEN_DIR + os.pathsep + self.env["PATH"], **extra}

    def last_run(self):
        task = json.loads((self.ws / ".taskrail" / "task.json").read_text(encoding="utf-8"))
        return json.loads(Path(task["execution"]["last_run"]["meta_path"]).read_text(encoding="utf-8"))

    def test_1_taskrail_alone_is_unchanged(self):
        self.cli("run", "--adapter", "shell")
        z = self.last_run()["zen"]
        self.assertEqual((z["discovered"], z["invoked"], z["available"]), (False, False, False))

    def test_2_both_installed_auto_discovery_and_real_diagnostics(self):
        self.cli("run", "--adapter", "shell", env=self.with_zen())
        m = self.last_run()
        z = m["zen"]
        self.assertEqual((z["discovered"], z["compatible"], z["invoked"], z["available"]), (True, True, True, True), z)
        self.assertIn(z["decision"], ("fit", "wait"))
        self.assertTrue(z["zen_version"].startswith("0."))
        self.assertTrue(Path(z["zen_path"]).is_absolute())
        self.assertIn("advisory", z["used"])
        self.assertEqual(m["state"], "checkpointed")
        print(f"\nE2E receipt (auto): version={z['zen_version']} host={z['host']} decision={z['decision']} workers_fit={z['workers_fit']} "
              f"check_ms={z.get('check_ms')} integration_ms={z['integration_ms']}")

    def test_3_installed_after_taskrail(self):
        self.cli("run", "--adapter", "shell")
        self.assertFalse(self.last_run()["zen"]["discovered"])
        self.cli("run", "--adapter", "shell", env=self.with_zen())  # same TaskRail install; Zen appears on PATH
        self.assertTrue(self.last_run()["zen"]["available"])

    def test_4_zen_removed_falls_back(self):
        self.cli("run", "--adapter", "shell", env=self.with_zen())
        self.cli("run", "--adapter", "shell")  # Zen gone from PATH; the discovery cache must not resurrect it
        z = self.last_run()["zen"]
        self.assertEqual((z["discovered"], z["available"]), (False, False))

    def test_5_incompatible_untrusted_malfunctioning(self):
        cases = []
        if OLD_ZEN:
            cases.append(("incompatible", {"TASKRAIL_ZEN_PATH": OLD_ZEN}))
        junk = shutil.which("hostname")  # a real executable that is not Zen: prints a hostname, no version
        if junk:
            cases.append(("malfunctioning", {"TASKRAIL_ZEN_PATH": junk}))
        planted = self.ws / ("zen.exe" if os.name == "nt" else "zen")
        shutil.copy2(Path(ZEN_DIR) / planted.name, planted)
        cases.append(("untrusted workspace copy", {"PATH": str(self.ws) + os.pathsep + self.env["PATH"]}))
        for name, extra in cases:
            with self.subTest(name):
                self.cli("run", "--adapter", "shell", env={**self.env, **extra})
                m = self.last_run()
                self.assertFalse(m["zen"]["available"], m["zen"])
                self.assertEqual(m["state"], "checkpointed")  # the worker still ran normally

    def test_6_opt_out(self):
        self.cli("run", "--adapter", "shell", env=self.with_zen(TASKRAIL_ZEN="off"))
        self.assertNotIn("zen", self.last_run())
        self.assertFalse((Path(self.env["TASKRAIL_HOME"]) / "zen_check_cache.json").exists())

    def test_7_capacity_combines_economic_and_hardware(self):
        out = json.loads(self.cli("capacity", "--workers", "6", "--worker-tokens", "1000", "--mib", "256", "--cores", "0.1",
                                  "--pool-mib", "512", "--json", env=self.with_zen()).stdout)
        self.assertEqual(out["economic_limit"], 5)          # 5000 remaining // 1000
        self.assertEqual(out["hardware_limit"], out["hardware"]["workers_fit"])
        self.assertLessEqual(out["hardware_limit"], 2)       # the 512 MiB pool holds at most two 256 MiB workers
        self.assertEqual(out["recommended"], min(5, out["hardware_limit"]))
        # concurrent assessments: all answer, none over the hardware limit
        procs = [subprocess.Popen([TR_PY, "-m", "taskrail.cli", "capacity", "--workers", "4", "--mib", "256", "--cores", "0.1", "--pool-mib", "512", "--json"],
                                  cwd=self.ws, env=self.with_zen(), stdout=subprocess.PIPE, text=True) for _ in range(3)]
        outs = [json.loads(p.communicate(timeout=120)[0]) for p in procs]
        self.assertTrue(all(o["recommended"] <= 2 for o in outs))

    def test_8_enforced_dispatch_respects_both_limits(self):
        env = self.with_zen(TASKRAIL_ZEN="enforce", TASKRAIL_ZEN_MIB="64", TASKRAIL_ZEN_CORES="0.1", TASKRAIL_ZEN_WAIT="20")
        self.cli("run", "--adapter", "shell", env=env)
        m = self.last_run()
        self.assertIn("enforced", m["zen"]["used"])
        self.assertIsNotNone(m["zen"].get("receipt"), m["zen"])
        self.assertEqual(m["zen"]["receipt"]["status"], "completed")
        self.assertEqual(m["resources"]["source"], "zen queue receipt")
        print(f"\nE2E receipt (enforce): {json.dumps(m['resources'])}")
        # an impossible hardware request is deferred, not run
        p = self.cli("run", "--adapter", "shell", env={**env, "TASKRAIL_ZEN_MIB": str(1 << 30), "TASKRAIL_ZEN_WAIT": "0"}, check=False)
        self.assertEqual(p.returncode, zen.EXIT_DEFER, p.stderr)
        # no economic authorization (a task whose token budget was removed; `new` always sets one) defers too
        tp = self.ws / ".taskrail" / "task.json"
        task = json.loads(tp.read_text(encoding="utf-8"))
        task["execution"]["budget"].pop("max_tokens", None)
        task["execution"]["state"] = "checkpointed"
        tp.write_text(json.dumps(task), encoding="utf-8")
        canonical = self.ws / ".taskrail" / "tasks" / f"{task['id']}.json"
        if canonical.exists():
            canonical.write_text(json.dumps(task), encoding="utf-8")
        p = self.cli("run", "--adapter", "shell", env=env, check=False)
        # either TaskRail's own budget validation refuses it first, or the Zen enforcement defers it; it never runs
        self.assertIn(p.returncode, (1, zen.EXIT_DEFER), p.stdout + p.stderr)
        self.assertTrue("economic authorization unavailable" in p.stderr or "max_tokens" in p.stdout + p.stderr)

    def test_9_router_lane_path(self):
        """taskrail-router CLI lanes (routing.run_cli, the production function) consult Zen too; SSH-host lanes never do."""
        fake = self.ws.parent / "fake_cli.py"
        fake.write_text("import sys\nprint('ok:' + sys.stdin.read()[:20])\n", encoding="utf-8")
        log = self.ws.parent / "spend.jsonl"
        driver = (
            "import json, pathlib, sys\n"
            "from taskrail import routing\n"
            "root = pathlib.Path(sys.argv[1]); log = pathlib.Path(sys.argv[2]); fake = sys.argv[3]; host = sys.argv[4]\n"
            "acct = {'kind': 'cli', 'cmd': [sys.executable, fake]}\n"
            "if host != '-': acct['host'] = host\n"
            "cfg = {'spend_log': str(log), 'policy': {'cheap': ['lane']}, 'accounts': {'lane': acct}}\n"
            "try:\n"
            "    rc, out = routing.run_cli(cfg, 'lane', 'TASKTEXT', root, log, 'p/t.md', root)\n"
            "    print('RC', rc)\n"
            "except OverflowError as e:\n"
            "    print('DEFERRED', e)\n")

        def lane(env, host="-"):
            return subprocess.run([TR_PY, "-c", driver, str(self.ws), str(log), str(fake), host], cwd=self.ws, env=env,
                                  text=True, capture_output=True, timeout=300)

        def rows():
            return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.strip()] if log.exists() else []

        p = lane(self.with_zen())
        self.assertIn("RC 0", p.stdout, p.stdout + p.stderr)
        z = [r for r in rows() if r.get("kind") == "reservation"][-1].get("zen")
        self.assertTrue(z and z["available"] and z["zen_version"], z)
        self.assertIn(z["decision"], ("fit", "wait"))
        n = len(rows())
        p = lane(self.with_zen(TASKRAIL_ZEN="enforce", TASKRAIL_ZEN_MIB=str(1 << 30)))
        self.assertIn("DEFERRED", p.stdout, p.stdout + p.stderr)
        self.assertEqual(len(rows()), n, "a deferral must not reserve or run anything")
        if shutil.which("ssh"):  # a host lane: Zen measures only this machine, so it is never consulted
            hp = lane(self.with_zen(TASKRAIL_ZEN="enforce", TASKRAIL_ZEN_MIB=str(1 << 30)), host="taskrail-test-unreachable")
            self.assertNotIn("TASKRAIL_ZEN", hp.stdout + hp.stderr, "a host lane must never be deferred by Zen")
            for r in rows()[n:]:
                self.assertNotIn("zen", r)


HOLD_SCRIPT = (
    "import pathlib, sys, time\n"
    "d = pathlib.Path(sys.argv[1]); (d / 'held').write_text('')\n"
    "end = time.time() + 120\n"
    "while not (d / 'release').exists() and time.time() < end: time.sleep(0.05)\n")
FAKE_AGENT = ("import sys, pathlib\n"
              "p = pathlib.Path('worker.txt'); p.write_text((p.read_text(encoding='utf-8') if p.exists() else '') + sys.argv[sys.argv.index('-m') + 1] + '\\n', encoding='utf-8')\n")


@unittest.skipUnless(ZEN_DIR, "set TASKRAIL_TEST_ZEN_DIR to a directory with a real, compatible zen install")
class ResourceWait(unittest.TestCase):
    """A run started by an agent (TASKRAIL_CONTEXT=mcp, TASKRAIL_ZEN=enforce) waits in a REAL `zen queue` behind a real
    reservation; the permission is checked again when its turn comes. Zen state is private to the test and a reservation
    is only booked on paper: nothing allocates memory. Sizes come from the machine's measured headroom."""

    def setUp(self):
        from taskrail import authorization
        self.authorization = authorization
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name).resolve()
        self.ws = self.d / "ws"
        self.ws.mkdir()
        self.flags = self.d / "flags"
        self.flags.mkdir()
        self.zexe = str(Path(ZEN_DIR) / ("zen.exe" if os.name == "nt" else "zen"))
        zen_dirs = {k: str(self.d / k) for k in ("zstate", "zconf")}
        base_path = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep)
                                    if p and not (Path(p) / ("zen.exe" if os.name == "nt" else "zen")).exists())
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TASKRAIL_")}
        self.env.update(TASKRAIL_HOME=str(self.d / "home"), TASKRAIL_AUTH_DIR=str(self.d / "auth"), ZEN_STATE_DIR=zen_dirs["zstate"],
                        ZEN_CONFIG_DIR=zen_dirs["zconf"], PYTHONIOENCODING="utf-8", GIT_CEILING_DIRECTORIES=str(self.d),
                        PATH=ZEN_DIR + os.pathsep + base_path)
        if TR_PY == sys.executable:
            self.env["PYTHONPATH"] = str(REPO_ROOT)
        patch = mock.patch.dict(os.environ, {"TASKRAIL_AUTH_DIR": self.env["TASKRAIL_AUTH_DIR"]})
        patch.start()
        self.addCleanup(patch.stop)
        (self.d / "fake.py").write_text(FAKE_AGENT, encoding="utf-8")
        nt = os.name == "nt"
        self.agent = self.d / ("agent.cmd" if nt else "agent")
        self.agent.write_text(f'@"{sys.executable}" "{self.d / "fake.py"}" %*\r\n' if nt else f'#!/bin/sh\nexec "{sys.executable}" "{self.d / "fake.py"}" "$@"\n', encoding="utf-8")
        self.agent.chmod(0o755)
        (self.d / "check.py").write_text("import pathlib, sys; sys.exit(0 if pathlib.Path('worker.txt').exists() else 1)", encoding="utf-8")
        self.check = f'"{sys.executable}" "{self.d / "check.py"}"'.replace("\\", "/")
        (self.d / "hold.py").write_text(HOLD_SCRIPT, encoding="utf-8")
        (self.ws / "w.py").write_text("open('n.txt', 'a').write('x')", encoding="utf-8")
        self.cmd = f'"{sys.executable}" w.py'.replace("\\", "/")
        # Reservation size from what Zen measures as free right now (on paper only). Skip, never fail, on a busy machine.
        probe = subprocess.run([self.zexe, "check", "--mib", "64", "--cores", "0.1", "--workers", "1", "--json"], env=self.env, text=True,
                               capture_output=True, timeout=60)
        try:
            free = json.loads(probe.stdout)
        except ValueError:
            self.skipTest("zen check gave no JSON: " + probe.stdout[:80] + probe.stderr[:80])
        if free["free_mib"] < 512 or free["free_cores"] < 0.5:
            self.skipTest(f"not enough measured headroom for a real wait (free {free['free_mib']} MiB, {free['free_cores']} cores)")
        self.mib = int(free["free_mib"] * 0.6)  # one such reservation leaves too little for a second
        if not self.place_free(retry=False):  # the probe used below to prove a place was released must pass on a quiet queue first
            self.skipTest("the machine has no CPU headroom for even a tiny queued job now")
        self.holder = None
        self.addCleanup(self.stop_holder)
        self.procs = []
        self.addCleanup(self.stop_procs)

    # --- helpers -----------------------------------------------------------------------------------------------------
    def tr(self, *args, **env):
        return subprocess.run([TR_PY, "-m", "taskrail.cli", *args], cwd=self.ws, env={**self.env, **env}, text=True, encoding="utf-8",
                              capture_output=True, timeout=120, input="")

    def grant(self, **kw):
        kw.setdefault("worker", [str(self.agent), "agent"])
        kw.setdefault("checks", [self.check])
        return self.authorization.grant(self.ws, **kw)

    def setup_task(self, queue=False, max_minutes="1"):
        self.grant(commands=[self.cmd])
        for a in (("init",), ("new", "g", "--check-command", self.check, "--max-tokens", "1000", "--max-minutes", max_minutes, "--agent-command", self.cmd), ("context",)):
            self.assertEqual(self.tr(*a).returncode, 0, a)
        if queue:
            self.assertEqual(self.tr("policy", "set", "--allow-queue-dispatch").returncode, 0)
            self.assertEqual(self.tr("adapters", "add", "mine", "--command", self.cmd).returncode, 0)

    def hold(self):
        """A real holder: `zen queue` with a real reservation, running until the test releases it."""
        self.holder = subprocess.Popen([self.zexe, "queue", "--mib", str(self.mib), "--cores", "0.1", "--wait", "30", "--class", "tr-hold", "--",
                                        sys.executable, str(self.d / "hold.py"), str(self.flags)], cwd=self.d, env=self.env,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        end = time.time() + 40
        while not (self.flags / "held").exists() and self.holder.poll() is None and time.time() < end:
            time.sleep(0.05)
        if not (self.flags / "held").exists():
            self.skipTest("the holder did not get its reservation (headroom changed): " + (self.stop_holder() or ""))

    def release(self):
        (self.flags / "release").write_text("")
        if self.holder:
            self.holder.wait(timeout=30)

    def stop_holder(self):
        h, err = self.holder, ""
        if h is not None and h.poll() is None:
            (self.flags / "release").write_text("")
            try:
                h.wait(timeout=15)
            except subprocess.TimeoutExpired:
                h.kill()
                h.wait()
        if h is not None and h.stderr:
            err = h.stderr.read()
            h.stderr.close()
        self.holder = None
        return err

    def stop_procs(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            try:
                p.communicate()
            except ValueError:  # already collected by the test
                pass

    def run_env(self, **extra):
        return {**self.env, "TASKRAIL_CONTEXT": "mcp", "TASKRAIL_ZEN": "enforce", "TASKRAIL_ZEN_MIB": str(self.mib), "TASKRAIL_ZEN_CORES": "0.1",
                "TASKRAIL_ZEN_WAIT": "60", **extra}

    def start(self, how, **extra):
        args = {"command": ("run", "--adapter", "shell", "--command", self.cmd),
                "worker": ("run", "--adapter", "shell", "--instructions", "do it"),
                "queue": ("queue", "dispatch")}[how]
        p = subprocess.Popen([TR_PY, "-m", "taskrail.cli", *args], cwd=self.ws, env=self.run_env(**extra), text=True, encoding="utf-8",
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.procs.append(p)
        return p

    def tickets(self):
        """States of Zen's queue tickets, read-only; None when the (Zen-private) table cannot be read."""
        import sqlite3
        db = Path(self.env["ZEN_STATE_DIR"]) / "queue-v1.sqlite3"
        if not db.exists():
            return []
        try:
            con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
            try:
                return sorted(r[0] for r in con.execute("SELECT state FROM tickets"))
            finally:
                con.close()
        except sqlite3.Error:
            return None

    def wait_until_queued(self, proc):
        """The run is really waiting behind the holder: a waiting ticket exists, nothing started."""
        end = time.time() + 40
        while time.time() < end and proc.poll() is None:
            t = self.tickets()
            if t is None:
                time.sleep(6)
                break
            if "waiting" in t:
                break
            time.sleep(0.1)
        time.sleep(2)  # a real wait, not a race with the release
        self.assertIsNone(proc.poll(), "the run ended instead of waiting: " + (proc.communicate()[0] if proc.poll() is not None else ""))
        self.assertFalse((self.ws / "n.txt").exists() or (self.ws / "worker.txt").exists(), "the worker started while a reservation was held")

    def finish(self, proc):
        out = proc.communicate(timeout=90)[0]
        runs = sorted(self.ws.glob(".taskrail/**/run.json"), key=lambda f: f.stat().st_mtime_ns)
        return proc.returncode, out, (json.loads(runs[-1].read_text(encoding="utf-8")) if runs else {})

    def task_state(self):
        return json.loads(next(self.ws.glob(".taskrail/tasks/*.json")).read_text(encoding="utf-8"))["execution"]

    def ran(self):
        out = []
        for name in ("n.txt", "worker.txt"):
            f = self.ws / name
            if f.exists():
                out.append(f.read_text(encoding="utf-8"))
        return out

    def place_free(self, retry=True):
        """No live waiter stands in line: a tiny real job gets through at once (a waiter ahead of it would hold it back)."""
        end = time.time() + (20 if retry else 0)
        while True:
            r = subprocess.run([self.zexe, "queue", "--mib", "1", "--cores", "0.01", "--wait", "2", "--class", "tr-probe", "--", sys.executable, "-c", "pass"],
                               env=self.env, cwd=self.d, text=True, capture_output=True, timeout=60)
            if r.returncode == 0 or time.time() > end:
                return r.returncode == 0
            time.sleep(0.5)

    def assert_nothing_left(self):
        """No reservation held (Zen's own forecast sees none booked), no place in line, no process left in the workspace."""
        self.assertTrue(self.place_free(), "a waiting place is still held in Zen's queue")
        c = json.loads(subprocess.run([self.zexe, "check", "--mib", "64", "--cores", "0.1", "--workers", "1", "--json"], env=self.env, text=True,
                                      capture_output=True, timeout=60).stdout)
        self.assertEqual((c["reserved_mib"], c["reserved_cores"]), (0, 0), c)
        if os.name != "nt" and os.path.isdir("/proc"):
            end = time.time() + 10
            while True:
                left = [pid for pid in os.listdir("/proc") if pid.isdigit() and int(pid) != os.getpid() and _cwd_under(pid, self.d)]
                if not left or time.time() > end:
                    break
                time.sleep(0.2)
            self.assertEqual(left, [], "processes left running from this test")

    # --- scenarios ---------------------------------------------------------------------------------------------------
    def test_wait_then_valid_permission_runs_once(self):
        self.setup_task()
        self.hold()
        p = self.start("command")
        self.wait_until_queued(p)
        self.release()
        rc, out, run = self.finish(p)
        self.assertEqual((rc, self.ran()), (0, ["x"]), out)
        self.assertEqual(run["return_code"], 0, run)
        rec = run["zen"]["receipt"]
        self.assertEqual(rec["status"], "completed", rec)
        self.assertGreater(rec["wait_s"], 1.5, "the run did not wait in the queue")
        self.assert_nothing_left()

    def revoked(self, how, queue=False):
        self.setup_task(queue=queue)
        before = self.task_state()
        self.hold()
        p = self.start(how)
        self.wait_until_queued(p)
        self.assertEqual(self.tr("authorize", "--revoke").returncode, 0)
        waiting = self.tickets()  # still in line after the revocation, so its start can only come later
        self.release()
        if waiting is not None and "waiting" not in waiting:
            p.communicate(timeout=90)
            self.skipTest("the queue let the run start before the revocation: the machine's free memory grew meanwhile")
        rc, out, run = self.finish(p)
        self.assertEqual(self.ran(), [], "the worker started after the permission was revoked: " + out)
        self.assertEqual(run["state"], "refused", run)
        self.assertIn("no permission is recorded", out + json.dumps(run))
        self.assertNotEqual(rc, 0, out)
        if not queue:
            self.assertEqual(rc, 2, out)
            self.assertEqual(self.task_state(), before)
        self.assertNotIn("current_run_id", self.task_state())
        self.assertNotEqual(self.task_state()["state"], "running")
        self.assert_nothing_left()
        # a person grants again: the same task now runs, once, through the same real queue
        self.grant(commands=[self.cmd])
        rc, out, run = self.finish(self.start(how))
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.ran()), 1, self.ran())
        self.assertEqual(run["return_code"], 0, run)
        self.assert_nothing_left()

    def test_revoked_while_waiting_command(self):
        self.revoked("command")

    def test_revoked_while_waiting_approved_agent_instructions(self):
        self.revoked("worker")

    def test_revoked_while_waiting_queue_dispatch(self):
        self.revoked("queue", queue=True)

    def test_a_run_killed_while_waiting_never_starts_its_worker(self):
        self.setup_task()
        self.hold()
        p = self.start("command")
        self.wait_until_queued(p)
        p.kill()
        p.communicate()
        self.release()  # now it is the turn of the place the killed run left behind
        self.assertTrue(self.place_free())
        self.assertFalse(self.ran(), "a worker started although the run that asked for it was killed")
        self.assert_nothing_left()

    @unittest.skipIf(os.name == "nt", "Windows has no SIGTERM to handle")
    def test_a_terminated_or_interrupted_run_leaves_the_line_at_once(self):
        import signal
        for sig in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(sig=sig):
                self.setup_task()
                self.hold()
                p = self.start("command")
                self.wait_until_queued(p)
                p.send_signal(sig)
                p.communicate(timeout=20)
                self.assertTrue(self.place_free(retry=False), "the waiting place is still held")
                self.release()
                self.assertFalse(self.ran())
                (self.flags / "held").unlink(); (self.flags / "release").unlink()

    def test_timed_out_waiting_run_releases_its_place(self):
        self.setup_task(max_minutes="0.1")  # a 6 s limit on the whole run, which is spent waiting
        self.hold()
        p = self.start("command")
        rc, out, run = self.finish(p)
        self.assertFalse(self.ran(), out)
        self.assertNotEqual(rc, 0, out)
        self.assertNotEqual(self.task_state()["state"], "running")
        self.assertTrue(self.place_free(), "a timed-out run left a waiting place in Zen's queue")
        self.release()
        self.assert_nothing_left()


def _cwd_under(pid, root):
    try:
        return Path(os.readlink(f"/proc/{pid}/cwd")).resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    unittest.main()
