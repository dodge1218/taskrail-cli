import pathlib, tempfile, unittest

from taskrail import compress as C

PYTEST = "\n".join(["============ test session starts ============"] + [f"tests/test_m{i}.py::test_{i} PASSED [{i}%]" for i in range(400)] +
                   ["tests/test_x.py:42: AssertionError: expected 3.14159 got 2.71828", "FAILED tests/test_x.py::test_pi - AssertionError",
                    "WARNING: deprecated call in pkg/mod.py:17", "=== 1 failed, 400 passed, 2 skipped in 12.34s ==="])
TB = "\n".join([f"downloading chunk {i}/900 ({i * 3} KB)" for i in range(900)] +
               ["Traceback (most recent call last):", '  File "app/main.py", line 88, in run', "    x = cfg['id_7f3a']", "KeyError: 'id_7f3a'"])


class CompressTest(unittest.TestCase):
    def test_small_output_unchanged(self):
        t, m = C.compress("exit ok\nall good", limit=4000)
        self.assertEqual(t, "exit ok\nall good")

    def test_pytest_evidence_kept_and_shrunk(self):
        with tempfile.TemporaryDirectory() as d:
            t, m = C.compress(PYTEST, limit=3000, store=d)
            for must in ("tests/test_x.py:42: AssertionError: expected 3.14159 got 2.71828", "FAILED tests/test_x.py::test_pi - AssertionError",
                         "WARNING: deprecated call in pkg/mod.py:17", "=== 1 failed, 400 passed, 2 skipped in 12.34s ==="):
                self.assertIn(must, t)
            self.assertLess(len(t), len(PYTEST) / 2)
            self.assertEqual(pathlib.Path(m["stored"]).read_text(encoding="utf-8"), PYTEST)  # full output recoverable
            self.assertEqual(C.preserved(PYTEST, t), 1.0)

    def test_traceback_block_kept_and_progress_collapsed(self):
        t, _ = C.compress(TB, limit=2000)
        self.assertIn("KeyError: 'id_7f3a'", t)
        self.assertIn('  File "app/main.py", line 88, in run', t)
        self.assertIn("    x = cfg['id_7f3a']", t)
        self.assertLess(len(t), 4000)

    def test_ansi_and_carriage_returns_removed(self):
        t, _ = C.compress("\x1b[31merror: boom\x1b[0m\nprogress 10%\rprogress 100%", limit=4000)
        self.assertEqual(t, "error: boom\nprogress 100%")

    def test_pointer_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            t, m = C.compress(PYTEST, limit=3000, store=d, pointer_prefix=".taskrail/outputs/")
            self.assertIn(".taskrail/outputs/" + pathlib.Path(m["stored"]).name, t)


if __name__ == "__main__":
    unittest.main()


class HardCapKeepsEvidence(unittest.TestCase):
    def test_huge_output_keeps_errors_tail_and_size(self):
        from taskrail.compress import compress
        lines = []
        for i in range(20000):
            lines.append(f"progress step {i} of 20000 doing work on item {i * 7} with payload {'x' * (i % 50)}")
            if i in (3000, 9000, 15000):
                lines.append(f"src/mod{i}.py:{i}: error: undefined name 'foo{i}'")
        lines.append("{" + "a" * 50000 + "}")  # one giant minified line
        lines.append("FINAL: 3 errors, 0 warnings")
        out, meta = compress("\n".join(lines), limit=3000)
        self.assertLessEqual(len(out), 6000 + 200)
        for i in (3000, 9000, 15000):
            self.assertIn(f"src/mod{i}.py:{i}: error", out)
        self.assertIn("FINAL: 3 errors, 0 warnings", out)
        self.assertIn("chars cut]", out)
        self.assertIn("lines omitted", out)

    def test_few_giant_lines_keep_a_full_budget(self):
        from taskrail.compress import compress
        out, _ = compress("{" + "b" * 80000 + "}\nEND error: boom", limit=3000)
        self.assertGreater(len(out), 5000)
        self.assertLessEqual(len(out), 6200)
        self.assertIn("END error: boom", out)
