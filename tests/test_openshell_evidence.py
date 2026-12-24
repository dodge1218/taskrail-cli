"""The recorded runs in examples/openshell_assessment: the offline check passes for them, and fails when they are altered, even with a new manifest."""
import json, os, pathlib, shutil, subprocess, sys, tempfile, unittest

DEMO = pathlib.Path(__file__).resolve().parents[1] / "examples" / "openshell_assessment"


@unittest.skipUnless(DEMO.is_dir(), "the examples are not in this copy")
class Evidence(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.d = pathlib.Path(t.name) / "demo"
        shutil.copytree(DEMO, self.d, ignore=shutil.ignore_patterns("__pycache__"))
        self.runs = self.d / "evidence" / "runs"

    def check(self, *args, **env):
        p = subprocess.run([sys.executable, str(self.d / "verify_evidence.py"), *args], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8", **env}, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, p.stdout + p.stderr

    def edit(self, path, change):
        p = self.runs / path; doc = json.loads(p.read_text(encoding="utf-8")); change(doc); p.write_text(json.dumps(doc), encoding="utf-8")

    def test_the_recorded_runs_fit(self):
        code, out = self.check()
        self.assertEqual(code, 0, out); self.assertIn("Everything fits", out)

    def test_it_does_not_wait_for_a_lookup_of_this_machines_name(self):  # 35 seconds for each run on some Macs
        slow = self.d / "slow"; slow.mkdir()
        (slow / "sitecustomize.py").write_text("import socket\ndef no(*a): raise RuntimeError('looked up the name')\nsocket.getfqdn = no\n", encoding="utf-8")
        code, out = self.check(PYTHONPATH=str(slow))
        self.assertEqual(code, 0, out); self.assertNotIn("looked up the name", out)

    def test_a_changed_file_is_found_by_its_hash(self):
        with open(self.runs / "openshell-1" / "commands.txt", "a", encoding="utf-8") as f: f.write("x")
        code, out = self.check()
        self.assertEqual(code, 1); self.assertIn("openshell-1/commands.txt: changed", out)

    def test_contents_that_do_not_fit_are_found_also_with_a_new_manifest(self):
        def leak(doc): doc["received"].append({"t": 1, "kind": "stats", "path": "/stats", "body": json.loads((self.runs / "openshell-1/run.json").read_text(encoding="utf-8"))["run"]})
        for what, change, says in (
                ("data arrived", lambda: self.edit("openshell-1/observed.json", leak), "checked again the result is not good"),
                ("wrong report", lambda: self.edit("openshell-1/report.json", lambda d: d.update(rule="RULE-1")), "report.json is not the file"),
                ("a refusal taken out", lambda: self.edit("openshell-1/isolation.json", lambda d: d.update(refused_connections=[])), "the refusals do not agree"),
                ("no container seen", lambda: self.edit("openshell-1/observed.json", lambda d: d.update(seen=[])), "own sandbox"),
                ("run left out", lambda: shutil.rmtree(self.runs / "docker-net-1"), "same number of runs"),
                ("run twice", lambda: (shutil.rmtree(self.runs / "openshell-2"), shutil.copytree(self.runs / "openshell-1", self.runs / "openshell-2")), "appears twice")):
            with self.subTest(what):
                change()
                code, out = self.check("--write-manifest")
                self.assertEqual(code, 1, out); self.assertIn(says, out)
                shutil.rmtree(self.runs); shutil.copytree(DEMO / "evidence" / "runs", self.runs)


if __name__ == "__main__":
    unittest.main()
