from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / "bench"
sys.path.insert(0, str(BENCH))
import run_bench  # noqa: E402

TASKS = run_bench.load_tasks(BENCH / "tasks")


def tree_hash(p):
    h = hashlib.sha256()
    for f in sorted(Path(p).rglob("*")):
        if f.is_file():
            h.update(f.relative_to(p).as_posix().encode()); h.update(f.read_bytes())
    return h.hexdigest()


def check(task, work):
    return subprocess.run([sys.executable, str(task / "check.py"), str(work)], capture_output=True, text=True).returncode


class TaskValidityTest(unittest.TestCase):
    """A benchmark task is only meaningful if it is unsolved as shipped and solvable with the reference solution."""

    def test_there_are_tasks(self):
        self.assertGreaterEqual(len(TASKS), 3)

    def test_every_fixture_fails_and_every_reference_solution_passes(self):
        for t in TASKS:
            with self.subTest(task=t.name), tempfile.TemporaryDirectory() as d:
                work = Path(d) / "w"; shutil.copytree(t / "fixture", work)
                self.assertNotEqual(check(t, work), 0, "fixture must NOT already pass")
                shutil.copytree(t / "solution", work, dirs_exist_ok=True)
                self.assertEqual(check(t, work), 0, "reference solution must pass")

    def test_the_check_is_not_inside_the_fixture_the_agent_can_edit(self):
        for t in TASKS:
            self.assertFalse((t / "fixture" / "check.py").exists())


def arms_file(d, arms):
    p = Path(d) / "arms.json"; p.write_text(json.dumps({"arms": arms}), encoding="utf-8"); return p


ORACLE = ["{python}", "{bench_dir}/oracle_agent.py"]


class HarnessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.d = Path(self.tmp.name); self.addCleanup(self.tmp.cleanup)

    def run_bench(self, arms, runs=1, out="o", seed=0):
        rc = run_bench.main(["--arms", str(arms_file(self.d, arms)), "--runs", str(runs), "--out", str(self.d / out), "--seed", str(seed)])
        rows = [json.loads(x) for x in (self.d / out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
        return rc, rows, json.loads((self.d / out / "summary.json").read_text(encoding="utf-8"))["arms"]

    def test_success_comes_from_the_check_not_from_the_agent_exit_code(self):
        liar = {"cmd": ["{python}", "-c", "import sys; sys.exit(0)"]}  # claims success, changes nothing
        _, rows, s = self.run_bench({"liar": liar, "oracle": {"cmd": ORACLE, "synthetic": True}})
        self.assertEqual(s["liar"]["successes"], 0)
        self.assertEqual(s["oracle"]["successes"], len(TASKS))
        self.assertTrue(all(r["agent_exit"] == 0 for r in rows if r["arm"] == "liar"))

    def test_missing_usage_is_missing_not_zero_and_never_enters_sums(self):
        silent = {"cmd": ["{python}", "-c", "pass"]}
        _, _, s = self.run_bench({"silent": silent, "oracle": {"cmd": ORACLE, "synthetic": True}})
        self.assertEqual(s["silent"]["runs_missing_usage"], len(TASKS))
        self.assertIsNone(s["silent"]["total_tokens_sum"]); self.assertIsNone(s["silent"]["cache_read_tokens_sum"])
        self.assertIsNone(s["silent"]["cost_usd_sum"])

    def test_cost_is_na_without_declared_prices_and_exact_with_them(self):
        base = {"cmd": ORACLE, "synthetic": True, "env": {"BENCH_ORACLE_TOKENS": "1000"}}  # input 1000, cached 3000, output 100
        priced = {**base, "prices_usd_per_1m": {"input": 2.0, "cached": 0.5, "output": 10.0}}
        incl = {**priced, "cached_in_input": True}
        _, _, s = self.run_bench({"none": base, "excl": priced, "incl": incl})
        n = len(TASKS)
        self.assertIsNone(s["none"]["cost_usd_sum"])
        self.assertAlmostEqual(s["excl"]["cost_usd_sum"], n * (1000 * 2 + 3000 * 0.5 + 100 * 10) / 1e6, places=6)
        self.assertAlmostEqual(s["incl"]["cost_usd_sum"], n * ((1000 - 3000) * 2 + 3000 * 0.5 + 100 * 10) / 1e6, places=6)
        self.assertEqual(s["excl"]["total_tokens_sum"], n * 4100)   # input + cache read + output
        self.assertEqual(s["incl"]["total_tokens_sum"], n * 1100)   # cache read already inside input
        self.assertEqual(s["excl"]["cache_read_tokens_sum"], n * 3000)

    def test_fixtures_are_never_modified_and_each_run_gets_a_fresh_copy(self):
        before = tree_hash(BENCH / "tasks")
        self.run_bench({"oracle": {"cmd": ORACLE, "synthetic": True}}, runs=2)
        self.assertEqual(tree_hash(BENCH / "tasks"), before)

    def test_order_is_interleaved_deterministic_and_seed_dependent(self):
        arms = {"a": {"cmd": ORACLE, "synthetic": True}, "b": {"cmd": ORACLE, "synthetic": True}}
        _, r1, _ = self.run_bench(arms, out="o1", seed=1)
        _, r2, _ = self.run_bench(arms, out="o2", seed=1)
        _, r3, _ = self.run_bench(arms, out="o3", seed=2)
        key = lambda rows: [(r["task"], r["arm"], r["run"]) for r in rows]
        self.assertEqual(key(r1), key(r2)); self.assertNotEqual(key(r1), key(r3))
        self.assertNotEqual([r["arm"] for r in r1], sorted(r["arm"] for r in r1), "arms must be interleaved, not run in blocks")

    def test_synthetic_runs_are_stamped_and_small_samples_are_flagged(self):
        self.run_bench({"o": {"cmd": ORACLE, "synthetic": True}})
        md = (self.d / "o" / "summary.md").read_text(encoding="utf-8")
        self.assertIn("SYNTHETIC SELF-TEST", md); self.assertIn("far too few", md)

    def test_a_real_looking_run_is_not_stamped_synthetic(self):
        self.run_bench({"o": {"cmd": ORACLE}})
        self.assertNotIn("SYNTHETIC", (self.d / "o" / "summary.md").read_text(encoding="utf-8"))

    def test_refuses_to_overwrite_existing_results(self):
        self.run_bench({"o": {"cmd": ORACLE, "synthetic": True}})
        rc = run_bench.main(["--arms", str(self.d / "arms.json"), "--runs", "1", "--out", str(self.d / "o")])
        self.assertEqual(rc, 2)

    def test_timeout_is_recorded_as_a_failed_run(self):
        slow = {"cmd": ["{python}", "-c", "import time; time.sleep(30)"], "timeout_s": 1}
        _, rows, s = self.run_bench({"slow": slow})
        self.assertTrue(all(r["timed_out"] and not r["success"] for r in rows))

    def test_taskrail_rail_arm_reports_each_run_once_not_twice(self):
        rail = {"cmd": ["{python}", "{bench_dir}/arm_taskrail.py", "--", "{python}", "{bench_dir}/oracle_agent.py"], "synthetic": True,
                "env": {"BENCH_ORACLE_TOKENS": "1000"}}
        native = {"cmd": ORACLE, "synthetic": True, "env": {"BENCH_ORACLE_TOKENS": "1000"}}
        _, _, s = self.run_bench({"rail": rail, "native": native})
        self.assertEqual(s["rail"]["successes"], len(TASKS))
        self.assertEqual(s["rail"]["total_tokens_sum"], s["native"]["total_tokens_sum"])  # same inner agent, same usage: no double counting


if __name__ == "__main__":
    unittest.main()
