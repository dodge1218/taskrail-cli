"""A failed check tells the next worker everything at once, and not what a private check compares with."""
import contextlib
import io
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

from taskrail import checkoutput, cli

PY = f'"{sys.executable}"' if " " in sys.executable else sys.executable


class CheckFeedback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = pathlib.Path(tmp.name).resolve()
        self.project = self.top / "project"
        self.project.mkdir()
        self.private = self.top / "private"
        self.private.mkdir()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.project)
        self.run_cli("init")

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                cli.main(list(argv))
            except SystemExit as exc:
                print(exc, file=out)
        return out.getvalue()

    def proof(self, *checks):
        self.run_cli("new", "x", *(f"--check-command={PY} {c.as_posix()}" for c in checks))
        self.run_cli("context", "--repo", ".")
        self.run_cli("run", "--dry")
        return self.run_cli("proof", "--check-acceptance", "--strict")

    def check(self, name, text, folder=None):
        path = (folder or self.private) / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_every_failed_check_is_named(self):
        out = self.proof(*(self.check(f"c{i}.py", f"raise SystemExit('problem number {i}')") for i in range(1, 6)))
        for i in range(1, 6):
            self.assertIn(f"problem number {i}", out)

    def test_every_problem_one_check_prints_is_named(self):
        out = self.proof(self.check("c.py", "for i in range(30): print(f'row {i} has a wrong total')\nraise SystemExit(1)"))
        for i in range(30):
            self.assertIn(f"row {i} has a wrong total", out)
            self.assertIn(f"row {i} has a wrong total", self.run_cli("review") if i in (0, 29) else out)

    def test_the_error_at_the_end_of_a_long_traceback_is_shown(self):
        deep = "\n".join(f"def a_rather_long_function_name_{i}(): a_rather_long_function_name_{i + 1}()" for i in range(9))
        out = self.proof(self.check("c.py", deep + "\ndef a_rather_long_function_name_9(): raise ValueError('the real cause')\na_rather_long_function_name_0()"))
        self.assertIn("ValueError: the real cause", out)

    def test_source_of_a_private_check_is_not_quoted(self):
        out = self.proof(self.check("c.py", "got = 1\nassert got == 40 + 2, 'the total is wrong'\n"))
        self.assertIn("the total is wrong", out)
        self.assertNotIn("40 + 2", out)

    def test_nor_when_it_is_named_by_a_relative_path(self):
        self.check("c.py", "got = 1\nassert got == 40 + 2, 'the total is wrong'\n")
        out = self.proof(pathlib.PurePosixPath("../private/c.py"))
        self.assertIn("the total is wrong", out)
        self.assertNotIn("40 + 2", out)

    def test_source_inside_the_project_is_still_quoted(self):
        out = self.proof(self.check("c.py", "got = 1\nassert got == 40 + 2\n", self.project))
        self.assertIn("assert got == 40 + 2", out)

    def assert_hidden(self, out, *shown):
        self.assertIn("Verification: failed", out)
        self.assertNotIn("4711", out)
        self.assertIn("withheld", out)
        for text in shown:
            self.assertIn(text, out)

    def test_an_exception_group_does_not_quote_a_private_check(self):
        if sys.version_info < (3, 11):
            self.skipTest("ExceptionGroup is new in Python 3.11")
        out = self.proof(self.check("c.py", "def f():\n    want = 4711; raise ValueError('total is wrong')\ntry: f()\nexcept ValueError as e: raise ExceptionGroup('two', [e])"))
        self.assert_hidden(out, "ValueError: total is wrong")

    def test_a_syntax_error_does_not_quote_a_private_check(self):
        self.assert_hidden(self.proof(self.check("c.py", "want = 4711 4712\n")), "SyntaxError")

    def test_a_warning_does_not_quote_a_private_check(self):
        out = self.proof(self.check("c.py", "import warnings\nwarnings.warn('old') or 4711\nraise SystemExit(1)"))
        self.assert_hidden(out)

    def test_reports_in_other_formats_do_not_quote_a_private_check(self):
        for report in ("    def test_x():\n>       assert total() == 4711\nE       assert 3 == 4711\n\nc.py:2: AssertionError\nFAILED c.py::test_x - assert 3 == 4711",
                       "E       assert 3 == 4711", "FAILED ../private/c.py:7 - 4711", "3c3\n< 3\n---\n> 4711", "+ [ 3 = 4711 ]", "c.js\n\n  if (total !== 4711) {\n  ^\n",
                       "7 | want = 4711"):
            with self.subTest(report=report):
                self.assert_hidden(self.proof(self.check("c.py", f"print({report!r})\nraise SystemExit(1)")))

    def test_a_private_file_loaded_by_a_check_in_the_project_is_not_quoted(self):
        self.check("rules.py", "def rule(x):\n    assert x == 4711, 'the total is wrong'\n")
        out = self.proof(self.check("c.py", "import sys; sys.path.insert(0, '../private')\nimport os; sys.path[0] = os.path.abspath('../private')\nfrom rules import rule\nrule(3)", self.project))
        self.assert_hidden(out, "the total is wrong")

    def test_plain_problems_survive_a_private_crash(self):
        out = self.proof(self.check("c.py", "for i in range(5): print(f'row {i} is wrong')\nprint('- the header is missing')\nassert 3 == 4711"))
        self.assert_hidden(out, *(f"row {i} is wrong" for i in range(5)), "the header is missing", "AssertionError")

    def test_a_report_of_a_check_in_the_project_is_complete(self):
        out = self.proof(self.check("c.py", "print('    def test_x():\\n>       assert 3 == 4711')\nprint('second problem')\nraise SystemExit(1)", self.project))
        self.assertIn("assert 3 == 4711 | second problem", out)
        self.assertNotIn("withheld", out)

    def test_an_installed_test_runner_is_not_a_private_file(self):
        venv = self.top / "venv"
        (venv / "bin").mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text("", encoding="utf-8")
        runner = venv / "bin" / "runner"
        runner.write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        self.assertFalse(checkoutput.is_private(f"{runner.as_posix()} -q", "", self.project))
        self.assertTrue(checkoutput.is_private(f"{runner.as_posix()} -q ../private", "", self.project))
        self.assertTrue(checkoutput.is_private("sh $CHECKS_NOT_SET/run.sh", "", self.project))

    def test_secrets_are_removed_before_the_text_is_cut(self):
        key = "ghp_" + "a1B2" * 9
        for folder in (self.private, self.project):
            with self.subTest(folder=folder.name), mock.patch.dict(os.environ, {"SHOP_PASSWORD": "correct-horse-battery"}):
                out = self.proof(self.check("c.py", f"print('login {key} and correct-horse-battery refused')\nraise SystemExit(1)", folder))
                self.assertIn("refused", out)
                self.assertNotIn(key, out)
                self.assertNotIn("correct-horse-battery", out)
                stored = "".join(p.read_text(encoding="utf-8") for p in self.project.glob(".taskrail/**/*.json"))
                self.assertNotIn("correct-horse-battery", stored)

    def test_output_that_is_far_too_long_says_that_it_was_cut(self):
        out = self.proof(self.check("c.py", "print('x' * 9000)\nraise SystemExit('last line')"))
        self.assertIn("earlier characters left out", out)
        self.assertIn("last line", out)
        self.assertLess(len(out), 6000)


if __name__ == "__main__":
    unittest.main()
