import json, pathlib, sys, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from taskrail import guarded  # noqa: E402


class GuardState(unittest.TestCase):
    """Independent review item 2: corrupt persisted guard state must not silently reset limits."""

    def test_corrupt_state_fails_closed_and_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            p = pathlib.Path(t) / "state.json"
            p.write_text("{not json", encoding="utf-8")
            st = guarded.TaskState(p)
            self.assertIsNotNone(st.corrupt)
            st.save()
            self.assertEqual(p.read_text(encoding="utf-8"), "{not json")  # evidence preserved, not replaced by empty state

    def test_wrong_shape_is_corrupt_too(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            p = pathlib.Path(t) / "state.json"
            p.write_text(json.dumps({"steps_total": "lots"}), encoding="utf-8")
            self.assertIsNotNone(guarded.TaskState(p).corrupt)
            p.write_text("[]", encoding="utf-8")
            self.assertIsNotNone(guarded.TaskState(p).corrupt)

    def test_valid_state_round_trips_atomically(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            p = pathlib.Path(t) / "s" / "state.json"
            st = guarded.TaskState(p)
            st.d["steps_total"] = 7
            st.save()
            self.assertEqual(guarded.TaskState(p).d["steps_total"], 7)
            self.assertEqual([x.name for x in p.parent.iterdir()], ["state.json"])  # no temp files left behind

    def test_executor_refuses_when_state_is_corrupt(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            p = pathlib.Path(t) / "state.json"
            p.write_text("{broken", encoding="utf-8")
            calls = []
            res = guarded.run_plan({"steps": [{"id": "a", "cmd": "echo hi", "effect": "pure"}]}, root=t, exec_fn=lambda c, to: calls.append(c) or (0, "hi", ""),
                                   policy=guarded.Policy(), state=guarded.TaskState(p))
            self.assertEqual(res["status"], "rejected")
            self.assertIn("unreadable", res["reason"])
            self.assertEqual(calls, [])  # nothing executed


class TaskIdentity(unittest.TestCase):
    def test_guard_dir_is_collision_free_for_similar_labels(self):
        import hashlib, re
        def key(root, task):
            label = f"{pathlib.Path(root).name}/{task}"
            return re.sub(r"[^A-Za-z0-9_-]", "_", label)[-40:] + "-" + hashlib.sha256(f"{root}|{task}".encode()).hexdigest()[:12]
        self.assertNotEqual(key("/a/proj", "t.md"), key("/a/proj", "t_md"))  # sanitised labels collide; identities must not
        self.assertNotEqual(key("/a/proj", "t"), key("/b/proj", "t"))
        src = (ROOT / "taskrail" / "router.py").read_text(encoding="utf-8")
        self.assertIn("hashlib.sha256(f\"{self.root.resolve()}|{a.task}\"", src)


if __name__ == "__main__":
    unittest.main()


class FileToolBoundaries(unittest.TestCase):
    """Independent review item 6: secret-name variants are denied and reads are bounded (a convenience filter, not a sandbox)."""

    def test_secret_variants_denied_and_normal_names_allowed(self):
        from taskrail.router import DENY_PATH as D
        for bad in [".env", "a/.env.local", ".env.production", "prod.env", "config/credentials.json", "k/id_rsa", "a.pem", ".ssh/config", ".aws/credentials"]:
            self.assertTrue(D.search(bad), bad)
        for ok in ["src/env.py", "docs/environment.md", ".github/x.yml", "README.md", "src/keyboard.py"]:
            self.assertFalse(D.search(ok), ok)

    def test_read_is_bounded(self):
        from taskrail import router
        self.assertLessEqual(router.MAX_READ_BYTES, 4_000_000)
        self.assertIn("fh.read(MAX_READ_BYTES + 1)", (ROOT / "taskrail" / "router.py").read_text(encoding="utf-8"))


class DurableIntent(unittest.TestCase):
    """Independent review item 5: a crash between a side effect and its record must not allow a silent second execution."""

    def test_interrupted_write_is_indeterminate_not_silently_repeated(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            p = pathlib.Path(t) / "state.json"
            plan = {"steps": [{"id": "w", "cmd": "make deploy", "effect": "write"}]}
            ran = []

            def crash(cmd, timeout):
                ran.append(cmd)
                # the process dies after the side effect, before completion is recorded: the intent was already saved
                raise KeyboardInterrupt
            st = guarded.TaskState(p)
            with self.assertRaises(KeyboardInterrupt):
                guarded.run_plan(plan, root=t, exec_fn=crash, policy=guarded.Policy(), state=st)
            self.assertEqual(len(ran), 1)
            st2 = guarded.TaskState(p)  # a new process reads what was persisted
            res = guarded.run_plan(plan, root=t, exec_fn=lambda c, to: ran.append(c) or (0, "", ""), policy=guarded.Policy(), state=st2)
            self.assertEqual(res["status"], "halted")
            self.assertIn("indeterminate", res["reason"])
            self.assertEqual(len(ran), 1)  # it was NOT run again

    def test_completed_write_clears_the_intent(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            st = guarded.TaskState(pathlib.Path(t) / "s.json")
            res = guarded.run_plan({"steps": [{"id": "w", "cmd": "echo x", "effect": "write"}]}, root=t, exec_fn=lambda c, to: (0, "x", ""), policy=guarded.Policy(), state=st)
            self.assertEqual(res["status"], "completed")
            self.assertEqual(st.d["intent"], [])
            self.assertEqual(len(st.d["write_done"]), 1)
