"""The ignore rules, checked by Git itself on synthetic names in a temporary repository."""
import pathlib, shutil, subprocess, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
RULES = ROOT / ".gitignore"

PRIVATE = """.env .env.local .env.production prod.env sub/.env .envrc server.pem tls.key cert.p12 id_rsa id_ed25519 deploy/id_ecdsa.pub credentials
credentials.json conf/credentials-prod.yaml provider-credentials.txt openclaw-provider-credentials.txt client_secret_1.json secrets/a.txt .secrets/key secrets.json .netrc .npmrc
.pypirc BENCHMARK_BUDGET.txt BENCHMARK_BUDGET_2.txt my_budget.txt sub/BUDGET.txt router.json resources.json resources.jsonl .taskrail/task.json
.claude/settings.local.json outputs/private/r.md private/r.md notes.private.md HANDOFF.md sub/HANDOFF_security.md security-coordination/x.md taskrail-audit/audit.json
exports/x.json taskrail-bundle-20260101T000000Z.tar.gz queue-dispatch-d-1.tar.gz queue-dispatch-d-1-raw.tar.gz github-issue-comment-task-1-raw.md github-issue-comment-task-1.md receipts/a.json receipts.jsonl runs.jsonl
run.log a.tmp a.bak a.sqlite a.sqlite3 a.db a.db-wal dist/x.whl build/lib/x.py pkg.egg-info/PKG-INFO .venv/pyvenv.cfg a/__pycache__/x.pyc .pytest_cache/x .coverage
.coverage.host.1 coverage.xml htmlcov/index.html .idea/x.xml .vscode/settings.json a.py.swp a.py~ .DS_Store""".split()

PUBLIC = """README.md LICENSE CHANGELOG.md pyproject.toml MANIFEST.in .gitignore .env.example taskrail/router.py taskrail/resources.py taskrail/redact.py
taskrail/data/capabilities.json examples/router.json examples/resources.json examples/new/receipts/RECEIPT.json examples/credentials.py docs/RESOURCES.md docs/BUDGETS.md
docs/QUEUE-DISPATCH-RECEIPTS.md docs/EXPORT-CLEANUP-POLICY.md docs/evidence/openclaw-e2e-receipt.json docs/HANDOFFS.md docs/schemas/export-deletion.schema.json
benchmarks/submissions/controlled/x/submission.json bench/exp3/history_extra/notes/NOTE-budget.md bench/results/x/runs/a/stats.json tests/test_secrets.py
.github/workflows/ci.yml skills/taskrail/SKILL.md examples/lanes/demo/TR-1.ledger.db examples/lanes/demo/TR-1.controller.log""".split()


def git(cwd, *a, data=None):
    return subprocess.run(["git", "-c", "core.excludesFile=", *a], cwd=cwd, input=data, capture_output=True)


@unittest.skipUnless(shutil.which("git") and RULES.is_file(), "needs git and the repository's .gitignore")
class GitIgnore(unittest.TestCase):
    def ignored(self, names):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(git(d, "init", "-q").returncode, 0)
            shutil.copy(RULES, pathlib.Path(d) / ".gitignore")
            for n in names:
                p = pathlib.Path(d) / n
                p.parent.mkdir(parents=True, exist_ok=True)
                if not p.exists():
                    p.write_text("synthetic")
            r = git(d, "check-ignore", "-z", "--stdin", data="\0".join(names).encode() + b"\0")
            self.assertIn(r.returncode, (0, 1), r.stderr)
            return set(r.stdout.decode().split("\0")) - {""}

    def test_private_files_are_ignored(self):
        self.assertEqual(set(PRIVATE) - self.ignored(PRIVATE), set())

    def test_public_files_can_be_added(self):
        self.assertEqual(self.ignored(PUBLIC), set())

    def test_no_tracked_file_is_ignored(self):
        r = git(ROOT, "ls-files", "-ci", "--exclude-standard")
        if r.returncode or not (ROOT / ".git").exists():
            self.skipTest("not a checkout")
        self.assertEqual(r.stdout.decode().splitlines(), [])


if __name__ == "__main__":
    unittest.main()
