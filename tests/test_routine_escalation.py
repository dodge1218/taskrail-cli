"""Routine read-only class: cheap tier, write_file refused, one escalation when the acceptance check fails."""
import json, pathlib, sys, tempfile, types, unittest
from unittest import mock

from taskrail import router, taskclass

EXAMPLE = json.loads((pathlib.Path(router.__file__).parent / "data" / "router.example.json").read_text(encoding="utf-8"))


def args(**kw):
    base = dict(tier=None, effort=None, max_turns=None, task_class=None, max_output_tokens=None, read_only=None)
    base.update(kw)
    return types.SimpleNamespace(**base)


class RoutineClass(unittest.TestCase):
    def test_example_routes_read_only_work_to_cheap_tier(self):
        a = args()
        d = taskclass.apply(a, EXAMPLE, "Parse the log in build.txt and list all failing test names.")
        self.assertEqual(d["task_class"], "routine")
        self.assertEqual((a.tier, a.read_only, a.class_escalate), ("cheap", True, "mid"))

    def test_complex_work_is_not_routine(self):
        a = args()
        self.assertEqual(taskclass.apply(a, EXAMPLE, "Extract the parser and refactor it for concurrency.")["task_class"], "intense")
        self.assertFalse(getattr(a, "read_only", None))

    def test_long_task_is_not_routine(self):
        a = args()
        self.assertNotEqual(taskclass.apply(a, EXAMPLE, "list all " + "x" * 3000)["task_class"], "routine")

    def test_explicit_cli_flag_kept(self):
        a = args(read_only=False)
        taskclass.apply(a, EXAMPLE, "Parse the log in build.txt.")
        self.assertFalse(a.read_only)


class ReadOnlyGuard(unittest.TestCase):
    def test_write_refused(self):
        with tempfile.TemporaryDirectory() as d:
            ag = router.Agent.__new__(router.Agent)
            ag.root = pathlib.Path(d).resolve(); ag.allow = [ag.root]; ag.read_only = True
            with self.assertRaises(PermissionError):
                ag.path("out.txt", write=True)
            self.assertEqual(ag.path("out.txt"), ag.root / "out.txt")  # reads still fine


class Escalation(unittest.TestCase):
    def run_main(self, accept_results, extra=()):
        calls = []
        with tempfile.TemporaryDirectory() as d:
            task = pathlib.Path(d, "TASK.md"); task.write_text("priority: routine\nlist all files", encoding="utf-8")
            cfg = pathlib.Path(d, "router.json"); cfg.write_text(json.dumps({"task_classes": EXAMPLE["task_classes"]}), encoding="utf-8")
            argv = ["taskrail-router", "--task", str(task), "--root", d, "--config", str(cfg), "--accept-cmd", "check", *extra]
            res = iter(accept_results)
            with mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(router, "_dispatch", side_effect=lambda a, reclassify=True: (calls.append(a.tier) if not reclassify else (calls.append("cheap"), setattr(a, "tier", "cheap"), setattr(a, "class_escalate", "mid"))) and 0 or 0), \
                 mock.patch.object(router, "_accept", side_effect=lambda a: next(res)):
                rc = router.main()
        return rc, calls

    def test_pass_first_time_no_escalation(self):
        rc, calls = self.run_main([True])
        self.assertEqual((rc, calls), (0, ["cheap"]))

    def test_fail_then_escalate_once(self):
        rc, calls = self.run_main([False, True])
        self.assertEqual((rc, calls), (0, ["cheap", "mid"]))

    def test_fail_twice_reports_failure_and_stops(self):
        rc, calls = self.run_main([False, False])
        self.assertEqual((rc, calls), (4, ["cheap", "mid"]))

    def test_no_escalation_without_target(self):
        rc, calls = self.run_main([False], extra=["--escalate-tier", "cheap"])
        self.assertEqual((rc, calls), (4, ["cheap"]))


if __name__ == "__main__":
    unittest.main()
