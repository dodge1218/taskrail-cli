"""Release synchronization: the skillpack and README must describe the installed version, not a hypothetical one.
Deterministic; no model calls. Fails on: missing skills, commands or flags the CLI does not have, broken relative links,
invalid example config, and version mismatches between package, pyproject and the capability registry."""
import contextlib, io, json, pathlib, re, unittest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

import taskrail
from taskrail import cli, impact_cli

ROOT = pathlib.Path(__file__).resolve().parents[1]
REG = json.loads((ROOT / "taskrail" / "data" / "capabilities.json").read_text(encoding="utf-8"))
DOCS = sorted((ROOT / "skills").rglob("*.md")) + [ROOT / "README.md"]
CMD = re.compile(r"`((?:taskrail|taskrail-[a-z]+)(?: [^`]*)?)`")


def help_text(argv):
    """--help output of a taskrail command, in-process."""
    class Buf(io.StringIO):
        def reconfigure(self, **_):
            pass
    buf = Buf()
    with contextlib.redirect_stdout(buf), contextlib.suppress(SystemExit):
        if argv[0] == "taskrail":
            cli.main(argv[1:] + ["--help"])
        else:
            mod = {"taskrail-router": "taskrail.router", "taskrail-resources": "taskrail.resources", "taskrail-onboard": "taskrail.onboard",
                   "taskrail-mcp": None, "taskrail-audit": "taskrail.audit"}.get(argv[0])
            if mod:
                import subprocess, sys
                r = subprocess.run([sys.executable, "-m", mod, "--help"], capture_output=True, text=True, timeout=60, cwd=ROOT)
                return r.stdout + r.stderr
    return buf.getvalue()


def simple_toml(text):
    """The `key = "text"` lines of each table: all these tests need, for Python 3.10, which has no tomllib."""
    tables, table = {}, {}
    for line in text.splitlines():
        if m := re.fullmatch(r"\[([\w.-]+)\]\s*", line):
            table = tables.setdefault(m[1], {})
        elif m := re.fullmatch(r'([\w-]+) = "([^"\\]*)"\s*', line):
            table[m[1]] = m[2]
    return tables


def project():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if tomllib:
        return tomllib.loads(text)["project"]
    tables = simple_toml(text)
    return {**tables["project"], "scripts": tables["project.scripts"]}


class SkillpackSync(unittest.TestCase):
    @unittest.skipUnless(tomllib, "compares with tomllib")
    def test_the_python_310_reader_agrees_with_tomllib(self):
        tables, full = simple_toml((ROOT / "pyproject.toml").read_text(encoding="utf-8")), project()
        self.assertEqual(tables["project.scripts"], full["scripts"])
        self.assertEqual(tables["project"]["version"], full["version"])

    def test_versions_agree(self):
        py = project()["version"]
        self.assertEqual(py, taskrail.__version__)
        self.assertEqual(REG["taskrail_version"], taskrail.__version__)

    def test_every_registered_skill_exists_with_matching_name(self):
        for sk in REG["skills"]:
            p = ROOT / "skills" / sk["name"] / "SKILL.md"
            self.assertTrue(p.exists(), p)
            head = p.read_text(encoding="utf-8").split("---")[1]
            self.assertIn(f"name: {sk['name']}", head)
            self.assertIn("description:", head)
            self.assertLess(len(p.read_text(encoding="utf-8").splitlines()), 80, f"{p} should stay concise (progressive disclosure)")

    def test_registered_commands_exist(self):
        scripts = project()["scripts"]
        sub = set(cli.build_parser()._subparsers._group_actions[0].choices) | set(impact_cli.DISPATCH)
        for c in REG["commands"]:
            parts = c["cli"].split()
            if parts[0] == "taskrail":
                self.assertIn(parts[1], sub, c["cli"])
            else:
                self.assertIn(parts[0], scripts, c["cli"])

    def test_documented_commands_and_flags_exist(self):
        scripts = project()["scripts"]
        sub = set(cli.build_parser()._subparsers._group_actions[0].choices) | set(impact_cli.DISPATCH)
        cache = {}
        bad = []
        for doc in DOCS:
            for m in CMD.finditer(doc.read_text(encoding="utf-8")):
                words = m.group(1).split()
                if words[0] == "taskrail":
                    if len(words) < 2 or words[1].startswith("-") or words[1] in ("skills", "Optimize", "is", "-"):
                        continue
                    if words[1] not in sub:
                        bad.append(f"{doc.name}: unknown command `{m.group(1)}`")
                        continue
                    key = tuple(words[:2])
                    if len(words) > 2 and re.fullmatch(r"[a-z][a-z-]+", words[2]):  # nested subcommand, e.g. `taskrail resources ingest`
                        key = tuple(words[:3])
                elif words[0] in scripts:
                    key = (words[0],)
                else:
                    if words[0].startswith("taskrail-") and (ROOT / "skills" / words[0]).exists():
                        continue  # a skill name, not a command
                    bad.append(f"{doc.name}: unknown program `{words[0]}`")
                    continue
                if key not in cache:
                    cache[key] = help_text(list(key))
                for flag in re.findall(r"(?<!\w)--[a-z][a-z-]*", m.group(1)):
                    if cache[key] and flag not in cache[key]:
                        bad.append(f"{doc.name}: `{' '.join(key)}` has no flag {flag}")
        self.assertEqual(bad, [])

    def test_relative_links_resolve(self):
        bad = []
        for doc in DOCS:
            for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", doc.read_text(encoding="utf-8")):
                if not (doc.parent / target).exists():
                    bad.append(f"{doc.relative_to(ROOT)} -> {target}")
            for ref in re.findall(r"`(reference/[\w./-]+\.md)`", doc.read_text(encoding="utf-8")):
                if not (doc.parent / ref).exists() and not any((p / ref).exists() for p in (ROOT / "skills").iterdir()):
                    bad.append(f"{doc.relative_to(ROOT)} -> {ref}")
        self.assertEqual(bad, [])

    def test_example_config_valid(self):
        ex = json.loads((ROOT / "taskrail" / "data" / "router.example.json").read_text(encoding="utf-8"))
        for k in ("accounts", "task_classes"):
            self.assertIn(k, ex)
        for name, cls in ex["task_classes"]["classes"].items():
            self.assertTrue(set(cls) <= {"tier", "effort", "max_turns", "max_output_tokens", "read_only", "escalate_tier", "_note"}, name)
            self.assertIn(cls.get("effort", "low"), ("none", "minimal", "low", "medium", "high", "xhigh"))
        for k in REG["config"]["router.json"]:
            self.assertTrue(k in ex or k in json.dumps(ex) or k in ("pools", "spend_log", "daily_token_cap", "tiers"), k)

    def test_not_supported_capabilities_not_advertised_as_commands(self):
        for doc in DOCS:
            t = doc.read_text(encoding="utf-8")
            for bare in ("`/stats`", "`/report`", "`/optimize`"):
                self.assertNotIn(bare, t, f"{doc.name} advertises an unsupported bare slash command {bare}")

    def test_help_runs_offline(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(impact_cli.help_main([]), 0)
        self.assertIn(taskrail.__version__, buf.getvalue())
        for sk in REG["skills"]:
            self.assertIn(sk["name"], buf.getvalue())


    def test_packaged_optimize_script_matches_skill(self):
        a = (ROOT / "skills" / "taskrail-optimize" / "scripts" / "assess.py").read_bytes().replace(b"\r\n", b"\n")
        b = (ROOT / "taskrail" / "data" / "optimize_assess.py").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(a, b, "run: cp skills/taskrail-optimize/scripts/assess.py taskrail/data/optimize_assess.py")


if __name__ == "__main__":
    unittest.main()
