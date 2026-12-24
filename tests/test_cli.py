from __future__ import annotations

import json
import os
import hashlib
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]


# the running interpreter, quoted: plain Windows has no `python3` on PATH (issue #5 follow-up)
PY3 = '"' + sys.executable.replace("\\", "/") + '"'


def posix(path: str) -> str:
    """CLI prints OS-native paths; compare them in POSIX form so asserts hold on Windows."""
    return path.replace("\\", "/")


class TaskRailCliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name).resolve()  # resolve: Windows temp dirs have 8.3 short names
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(REPO_ROOT)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            [sys.executable, "-m", "taskrail.cli", *args],
            cwd=self.workdir,
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )
        if check and completed.returncode != 0:
            self.fail(
                f"taskrail {' '.join(args)} failed with {completed.returncode}\n"
                f"stdout:\n{completed.stdout}\n"
                f"stderr:\n{completed.stderr}"
            )
        return completed

    def init_task_with_context(self, *new_args: str) -> None:
        self.run_cli("init", "--name", "test-project")
        self.run_cli("new", *new_args)
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")

    def read_state(self, name: str) -> dict:
        return json.loads((self.workdir / ".taskrail" / name).read_text(encoding="utf-8"))

    def active_task_id(self) -> str:
        return (self.workdir / ".taskrail" / "active-task").read_text(encoding="utf-8").strip()

    def assert_preflight_schema_shape(self, payload: dict) -> None:
        schema = json.loads((REPO_ROOT / "docs" / "schemas" / "queue-dispatch-preflight.schema.json").read_text(encoding="utf-8"))
        self.assertLessEqual(set(schema["required"]), set(payload))
        self.assertIsInstance(payload["created_at"], str)
        self.assertIsInstance(payload["plan_path"], str)
        self.assertIsInstance(payload["source_queue_path"], str)
        self.assertIsInstance(payload["ready"], bool)
        self.assertIsInstance(payload["would_dispatch"], bool)
        self.assertIsInstance(payload["blocking_reasons"], list)
        if payload["selected_task_id"] is None:
            self.assertIsNone(payload["goal"])
            self.assertIsNone(payload["worker_role"])
            self.assertIsNone(payload["expected_adapter"])
            self.assertIsNone(payload["adapter_readiness"])
            self.assertIsNone(payload["context"])
            self.assertIsNone(payload["proof_requirement"])
            return
        self.assertIsInstance(payload["selected_task_id"], str)
        self.assertIsInstance(payload["goal"], str)
        self.assertIsInstance(payload["expected_adapter"], dict)
        self.assertLessEqual({"name", "configured", "command"}, set(payload["expected_adapter"]))
        self.assertIsInstance(payload["adapter_readiness"], dict)
        self.assertLessEqual(
            {"adapter", "configured", "ready", "command_source", "policy", "bundle", "blocking_reasons"},
            set(payload["adapter_readiness"]),
        )
        self.assertLessEqual({"allow_queue_dispatch"}, set(payload["adapter_readiness"]["policy"]))
        self.assertLessEqual({"required", "files", "missing", "ready"}, set(payload["adapter_readiness"]["bundle"]))
        self.assertIsInstance(payload["context"], dict)
        self.assertLessEqual({"available", "path"}, set(payload["context"]))
        self.assertIsInstance(payload["proof_requirement"], str)

    def assert_queue_dispatch_receipt_schema_shape(self, payload: dict) -> None:
        schema = json.loads((REPO_ROOT / "docs" / "schemas" / "queue-dispatch.schema.json").read_text(encoding="utf-8"))
        self.assertLessEqual(set(schema["required"]), set(payload))
        self.assertIsInstance(payload["created_at"], str)
        self.assertIsInstance(payload["started_at"], str)
        self.assertIn(payload["status"], {"started", "completed", "failed"})
        self.assertIsInstance(payload["selected_task_id"], str)
        self.assertIsInstance(payload["goal"], str)
        self.assertIn(payload["adapter_mode"], {"dry-run", "configured-adapter"})
        self.assertIsInstance(payload["expected_adapter"], dict)
        self.assertIsInstance(payload["proof_requested"], bool)
        self.assertIsInstance(payload["proof_ran"], bool)
        self.assertIsInstance(payload["proof_next_hint"], str)
        self.assertIsInstance(payload["plan_path"], str)
        self.assertIsInstance(payload["will_execute_external_adapter"], bool)
        self.assertIsInstance(payload["receipt_path"], str)
        self.assertTrue(Path(payload["receipt_path"]).exists())
        self.assertTrue(posix(payload["plan_path"]).endswith(".taskrail/queue-plan.json"))

    def test_dry_run_proof_review_approval_gate_and_export(self) -> None:
        self.init_task_with_context(
            "prove dry run",
            "--check-command",
            "test -s .taskrail/task.json",
            "--max-minutes",
            "1",
        )
        self.run_cli("run", "--dry")
        self.run_cli("proof", "--check-acceptance", "--strict")
        review = self.run_cli("review", "--json")
        review_json = json.loads(review.stdout)
        self.assertEqual(review_json["checks"]["failed"], 0)
        self.assertIn("proof_summary", review_json)
        self.assertGreaterEqual(review_json["proof_summary"]["changed_files"]["total"], 0)
        self.assertGreaterEqual(review_json["proof_summary"]["artifacts"]["count"], 4)
        self.assertEqual(review_json["proof_summary"]["acceptance"]["total"], 1)
        self.assertEqual(review_json["proof_summary"]["acceptance"]["passed"], 1)
        self.assertIn("diff", review_json["proof_summary"])
        self.assertEqual(review_json["proof_summary"]["media"]["total"], 0)

        screenshot_path = self.workdir / "before-after.png"
        screenshot_path.write_bytes(b"fake image bytes")
        attach = json.loads(
            self.run_cli(
                "proof",
                "attach",
                "--screenshot",
                str(screenshot_path),
                "--label",
                "before after",
                "--note",
                "demo evidence",
                "--json",
            ).stdout
        )
        self.assertEqual(attach["task_id"], self.active_task_id())
        self.assertEqual(attach["media"]["type"], "screenshot")
        self.assertEqual(attach["media"]["copied"], False)
        self.assertEqual(attach["media_count"], 1)

        review_text = self.run_cli("review").stdout
        self.assertIn("proof_summary:", review_text)
        self.assertIn("- changed_files:", review_text)
        self.assertIn("- diff:", review_text)
        self.assertIn("- artifacts:", review_text)
        self.assertIn("- acceptance:", review_text)
        self.assertIn("- media: 1 total, 1 screenshots", review_text)

        dashboard = json.loads(self.run_cli("dashboard", "--json").stdout)
        self.assertEqual(dashboard["active_task"]["goal"], "prove dry run")
        self.assertEqual(dashboard["active_task"]["state"], "proof_ready")
        self.assertEqual(dashboard["active_task"]["approval"], "pending")
        self.assertTrue(dashboard["context"]["available"])
        self.assertTrue(dashboard["proof"]["exists"])
        self.assertEqual(dashboard["proof"]["review"]["checks"]["failed"], 0)
        self.assertIn("approve", dashboard["next_action"].lower())
        self.assertFalse((self.workdir / ".taskrail" / "queue.json").exists())

        dashboard_text = self.run_cli("dashboard").stdout
        self.assertIn("project: test-project", dashboard_text)
        self.assertIn("proof: ready", dashboard_text)
        self.assertIn("queue: runnable=", dashboard_text)
        self.assertIn("next_action:", dashboard_text)

        task_show = json.loads(self.run_cli("tasks", "show", "--json").stdout)
        self.assertEqual(task_show["id"], self.active_task_id())
        self.assertEqual(task_show["goal"], "prove dry run")
        self.assertEqual(task_show["worker_role"], "builder")
        self.assertEqual(task_show["state"], "proof_ready")
        self.assertEqual(task_show["approval"], "pending")
        self.assertEqual(task_show["budget"]["max_minutes"], 1.0)
        self.assertEqual(task_show["adapter_command"], "dry-run")
        self.assertTrue(Path(task_show["path"]).exists())

        task_show_text = self.run_cli("tasks", "show", self.active_task_id()).stdout
        self.assertIn("task:", task_show_text)
        self.assertIn("acceptance_checks:", task_show_text)
        self.assertIn("stop_conditions:", task_show_text)

        inspect = json.loads(self.run_cli("inspect", "--json").stdout)
        self.assertEqual(inspect["task"]["id"], self.active_task_id())
        self.assertEqual(inspect["context"]["included_count"], dashboard["context"]["included_files"])
        self.assertGreaterEqual(inspect["context"]["excluded"]["total"], 0)
        self.assertEqual(inspect["proof"]["policy_status"], "pass")
        self.assertEqual(inspect["proof"]["checks"]["failed"], 0)
        self.assertEqual(inspect["proof"]["approval"], "pending")
        self.assertEqual(inspect["proof"]["summary"]["acceptance"]["passed"], 1)
        self.assertGreaterEqual(inspect["proof"]["summary"]["artifacts"]["count"], 4)
        self.assertEqual(inspect["proof"]["summary"]["media"]["screenshots"], 1)
        self.assertEqual(inspect["proof"]["summary"]["media"]["items"][0]["path"], str(screenshot_path))
        self.assertTrue(Path(inspect["proof"]["artifact_paths"]["proof_path"]).exists())
        self.assertIn("stdout_path", inspect["proof"]["artifact_paths"])

        inspected_task_id = self.active_task_id()
        self.run_cli("new", "placeholder active task", "--max-minutes", "1")
        placeholder_task_id = self.active_task_id()
        inspect_by_id = json.loads(self.run_cli("inspect", "--task", inspected_task_id, "--json").stdout)
        self.assertEqual(inspect_by_id["task"]["id"], inspected_task_id)
        self.assertEqual(inspect_by_id["proof"]["policy_status"], "pass")
        self.assertIn(f".taskrail/task-artifacts/{inspected_task_id}/context.json", posix(inspect_by_id["context"]["path"]))
        self.assertEqual(self.active_task_id(), placeholder_task_id)
        self.run_cli("tasks", "use", inspected_task_id)

        inspect_text = self.run_cli("inspect").stdout
        self.assertIn("included_files:", inspect_text)
        self.assertIn("excluded_files:", inspect_text)
        self.assertIn("proof_policy: pass", inspect_text)
        self.assertIn("proof_summary:", inspect_text)
        self.assertIn("- media: 1 total, 1 screenshots", inspect_text)
        self.assertIn("artifact_paths:", inspect_text)

        approvals = json.loads(self.run_cli("approvals", "list", "--json").stdout)
        self.assertEqual(approvals["count"], 1)
        self.assertEqual(approvals["approvals"][0]["task_id"], self.active_task_id())
        self.assertEqual(approvals["approvals"][0]["proof_policy_status"], "pass")
        self.assertEqual(approvals["approvals"][0]["checks"]["failed"], 0)
        self.assertEqual(approvals["approvals"][0]["approval"], "pending")
        self.assertTrue(Path(approvals["approvals"][0]["proof_path"]).exists())
        self.assertFalse((self.workdir / ".taskrail" / "queue.json").exists())

        approvals_text = self.run_cli("approvals", "list").stdout
        self.assertIn("approval_waiting: 1", approvals_text)
        self.assertIn("policy=pass", approvals_text)
        self.assertIn("proof:", approvals_text)

        blocked = self.run_cli("gate", "publish", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("approval is not recorded", blocked.stderr)

        self.run_cli("approve", "--by", "reviewer", "--accept-unverified", "--note", "test: approval flow, not verification")
        self.run_cli("gate", "merge")
        unsigned = self.run_cli("gate", "publish", check=False)  # unsigned, undeclared work has no authority to publish
        self.assertNotEqual(unsigned.returncode, 0)
        self.assertIn("No signing key is configured", unsigned.stderr)
        self.run_cli("export")
        bundles = list((self.workdir / ".taskrail" / "exports").glob("*.tar.gz"))
        self.assertEqual(len(bundles), 1)
        with tarfile.open(bundles[0], "r:gz") as bundle:
            names = set(bundle.getnames())
        self.assertIn(".taskrail/task.json", names)
        self.assertIn(".taskrail/proof.json", names)

    def test_github_issue_import_and_export_are_local_only(self) -> None:
        self.run_cli("init", "--name", "github-fixture")
        issue_path = self.workdir / "issue.json"
        issue_path.write_text(
            json.dumps(
                {
                    "number": 17,
                    "html_url": "https://github.com/example/project/issues/17",
                    "title": "Ticket your friend to add the polish fix",
                    "body": "- [ ] Button label is clearer\n- [ ] Proof packet is attached",
                }
            ),
            encoding="utf-8",
        )
        imported = json.loads(self.run_cli("github", "issue", "import", str(issue_path), "--json").stdout)
        self.assertEqual(imported["goal"], "Ticket your friend to add the polish fix")
        self.assertEqual(imported["acceptance_checks"], 2)
        imported_task_id = imported["task_id"]
        task = json.loads((self.workdir / ".taskrail" / "tasks" / f"{imported_task_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(task["source"]["number"], 17)
        self.assertEqual(len(task["acceptance_checks"]), 2)

        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")
        screenshot_path = self.workdir / "proof.png"
        screenshot_path.write_bytes(b"fake image bytes")
        self.run_cli("proof", "attach", "--screenshot", str(screenshot_path))
        self.run_cli("approve", "--by", "reviewer", "--accept-unverified", "--note", "test: approval flow, not verification")
        exported = json.loads(self.run_cli("github", "issue", "export", "--task", imported_task_id, "--json").stdout)
        export_path = Path(exported["path"])
        self.assertTrue(export_path.exists())
        markdown = export_path.read_text(encoding="utf-8")
        self.assertIn("## TaskRail Proof Summary", markdown)
        self.assertIn("Ticket your friend to add the polish fix", markdown)
        self.assertIn("Acceptance:", markdown)
        self.assertIn("Media evidence:", markdown)
        self.assertIn("Generated locally by TaskRail. No network post was attempted.", markdown)

        markdown_issue = self.workdir / "issue.md"
        markdown_issue.write_text("# Markdown issue\n\n- [ ] Keep it local\n", encoding="utf-8")
        markdown_imported = json.loads(self.run_cli("github", "issue", "import", str(markdown_issue), "--json").stdout)
        self.assertEqual(markdown_imported["goal"], "Markdown issue")
        self.assertEqual(markdown_imported["acceptance_checks"], 1)

        remote = self.run_cli("github", "issue", "import", "https://github.com/example/project/issues/1", check=False)
        self.assertNotEqual(remote.returncode, 0)
        self.assertIn("Network GitHub import is out of scope", remote.stderr)

    def test_configured_adapter_checkpoint_and_unknown_adapter_refusal(self) -> None:
        self.init_task_with_context("adapter run", "--max-minutes", "1")
        unknown = self.run_cli("run", "--adapter", "unknown", check=False)
        self.assertNotEqual(unknown.returncode, 0)
        self.assertIn("Unknown adapter", unknown.stderr)

        self.run_cli("adapters", "add", "local-printf", "--command", "printf 'durable checkpoint\\n'")
        self.run_cli("run", "--adapter", "local-printf")
        task = self.read_state("task.json")
        self.assertEqual(task["execution"]["state"], "checkpointed")
        last_run = task["execution"]["last_run"]
        self.assertEqual(last_run["return_code"], 0)
        self.assertTrue(Path(last_run["stdout_path"]).exists())

    def test_task_index_and_active_task_selection(self) -> None:
        self.run_cli("init", "--name", "task-index")
        self.run_cli("new", "first task", "--max-minutes", "1")
        first_id = self.active_task_id()
        self.assertTrue((self.workdir / ".taskrail" / "tasks" / f"{first_id}.json").exists())

        self.run_cli("new", "second task", "--max-minutes", "1")
        second_id = self.active_task_id()
        self.assertNotEqual(first_id, second_id)
        self.assertTrue((self.workdir / ".taskrail" / "tasks" / f"{second_id}.json").exists())

        listed = json.loads(self.run_cli("tasks", "list", "--json").stdout)
        self.assertEqual(listed["active_task_id"], second_id)
        self.assertEqual(len(listed["tasks"]), 2)

        self.run_cli("tasks", "use", first_id)
        self.assertEqual(self.active_task_id(), first_id)
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        first_task = json.loads((self.workdir / ".taskrail" / "tasks" / f"{first_id}.json").read_text(encoding="utf-8"))
        second_task = json.loads((self.workdir / ".taskrail" / "tasks" / f"{second_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(first_task["execution"]["state"], "checkpointed")
        self.assertEqual(second_task["execution"]["state"], "draft")

    def test_active_task_has_canonical_artifacts_and_top_level_mirrors(self) -> None:
        self.run_cli("init", "--name", "task-artifacts")
        self.run_cli(
            "new",
            "first artifact task",
            "--agent-command",
            "printf 'first run\\n'",
            "--max-minutes",
            "1",
        )
        first_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "local-printf", "--command", "printf 'first run\\n'")
        self.run_cli("run", "--adapter", "local-printf")
        self.run_cli("proof")
        self.run_cli("bundle", "create")

        first_artifacts = self.workdir / ".taskrail" / "task-artifacts" / first_id
        self.assertTrue((first_artifacts / "context.json").exists())
        self.assertTrue((first_artifacts / "proof.json").exists())
        self.assertTrue((first_artifacts / "bundle" / "manifest.json").exists())
        self.assertTrue((first_artifacts / "artifacts").exists())
        self.assertEqual(self.read_state("context.json")["included_count"], json.loads((first_artifacts / "context.json").read_text())["included_count"])
        self.assertEqual(self.read_state("proof.json")["task_id"], first_id)

        self.run_cli("new", "second artifact task", "--max-minutes", "1")
        second_id = self.active_task_id()
        self.run_cli("context", "--repo", str(self.workdir), "--max-file-bytes", "1000000")
        self.assertEqual(self.read_state("context.json")["repo"], str(self.workdir))
        self.assertFalse((self.workdir / ".taskrail" / "proof.json").exists())
        self.assertFalse((self.workdir / ".taskrail" / "bundle").exists())
        self.assertFalse((self.workdir / ".taskrail" / "artifacts").exists())

        self.run_cli("tasks", "use", first_id)
        self.assertEqual(self.active_task_id(), first_id)
        self.assertEqual(self.read_state("proof.json")["task_id"], first_id)
        self.assertEqual(self.read_state("bundle/manifest.json")["task_id"], first_id)
        self.assertTrue((self.workdir / ".taskrail" / "artifacts").exists())
        self.assertNotEqual(first_id, second_id)

    def test_dependencies_and_worker_roles_gate_runs_and_bundle_metadata(self) -> None:
        self.run_cli("init", "--name", "dependency-roles")
        self.run_cli("new", "foundation task", "--check-command", "true", "--max-minutes", "1")
        foundation_id = self.active_task_id()

        self.run_cli(
            "new",
            "dependent task",
            "--depends-on",
            foundation_id,
            "--role",
            "verifier",
            "--max-minutes",
            "1",
        )
        dependent_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")

        listed = json.loads(self.run_cli("tasks", "list", "--json").stdout)
        dependent_row = next(row for row in listed["tasks"] if row["id"] == dependent_id)
        self.assertEqual(dependent_row["worker_role"], "verifier")
        self.assertEqual(dependent_row["dependencies"], [foundation_id])
        self.assertEqual(dependent_row["blocked_by"][0]["task_id"], foundation_id)
        self.assertEqual(dependent_row["blocked_by"][0]["required"], "verified")  # 0.2.0: default gate is verification, not "a proof packet exists"

        blocked = self.run_cli("run", "--dry", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Dependency gate blocked", blocked.stderr)

        self.run_cli("tasks", "use", foundation_id)
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")  # evidence packet only: acceptance checks were not run

        self.run_cli("tasks", "use", dependent_id)
        still_blocked = self.run_cli("run", "--dry", check=False)  # 0.2.0: a proof packet existing is NOT verification
        self.assertNotEqual(still_blocked.returncode, 0)
        self.assertIn("not verified", still_blocked.stderr)
        self.run_cli("tasks", "use", foundation_id)
        self.run_cli("proof", "--check-acceptance", "--strict")
        self.run_cli("tasks", "use", dependent_id)
        self.run_cli("run", "--dry")
        self.run_cli("bundle", "create")
        bundle = self.read_state("bundle/manifest.json")
        self.assertEqual(bundle["worker_role"], "verifier")
        self.assertEqual(bundle["dependencies"], [foundation_id])
        prompt = (self.workdir / ".taskrail" / "bundle" / "prompt.md").read_text(encoding="utf-8")
        self.assertIn("Worker role: verifier", prompt)
        self.assertIn(foundation_id, prompt)

        self.run_cli("policy", "set", "--dependency-gate", "approved")
        stricter = self.run_cli("run", "--dry", check=False)
        self.assertNotEqual(stricter.returncode, 0)
        self.assertIn("dependency is not approved", stricter.stderr)

        self.run_cli("tasks", "use", foundation_id)
        self.run_cli("approve", "--by", "reviewer", "--accept-unverified", "--note", "test: approval flow, not verification")
        self.run_cli("tasks", "use", dependent_id)
        self.run_cli("run", "--dry")

    def test_queue_status_next_and_notification_events(self) -> None:
        self.run_cli("init", "--name", "queue-events")
        self.run_cli("new", "approved foundation", "--max-minutes", "1")
        foundation_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")
        self.run_cli("approve", "--by", "reviewer", "--accept-unverified", "--note", "test: approval flow, not verification")

        self.run_cli("new", "approval waiting task", "--max-minutes", "1")
        waiting_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")

        self.run_cli(
            "new",
            "blocked queue task",
            "--depends-on",
            waiting_id,
            "--role",
            "reviewer",
            "--max-minutes",
            "1",
        )
        blocked_id = self.active_task_id()
        self.run_cli("policy", "set", "--dependency-gate", "approved")

        self.run_cli("new", "runnable queue task", "--role", "builder", "--max-minutes", "1")
        runnable_id = self.active_task_id()

        queue_status = json.loads(self.run_cli("queue", "status", "--json").stdout)
        self.assertTrue((self.workdir / ".taskrail" / "queue.json").exists())
        self.assertEqual(queue_status["counts"]["completed"], 1)
        self.assertEqual(queue_status["counts"]["approval_waiting"], 1)
        self.assertEqual(queue_status["counts"]["blocked"], 1)
        self.assertGreaterEqual(queue_status["counts"]["runnable"], 1)
        self.assertEqual(queue_status["groups"]["blocked"][0]["id"], blocked_id)
        self.assertEqual(queue_status["groups"]["blocked"][0]["blocked_by"][0]["task_id"], waiting_id)

        selected = json.loads(self.run_cli("queue", "next", "--json").stdout)["selected"]
        self.assertEqual(selected["id"], runnable_id)
        self.assertEqual(self.active_task_id(), runnable_id)

        approval = json.loads(self.run_cli("approve", "--task", waiting_id, "--by", "reviewer", "--accept-unverified", "--note", "test: approval flow, not verification", "--json").stdout)
        self.assertEqual(approval["task_id"], waiting_id)
        self.assertEqual(approval["approval"]["status"], "approved")
        self.assertEqual(approval["active_task_id"], runnable_id)
        self.assertEqual(self.active_task_id(), runnable_id)
        waiting_task = json.loads((self.workdir / ".taskrail" / "tasks" / f"{waiting_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(waiting_task["approval"]["status"], "approved")

        notifications_path = self.workdir / ".taskrail" / "notifications.jsonl"
        events = [json.loads(line) for line in notifications_path.read_text(encoding="utf-8").splitlines()]
        event_pairs = {(event["event"], event["task_id"]) for event in events}
        self.assertIn(("task_proof_ready", foundation_id), event_pairs)
        self.assertIn(("task_approval_waiting", waiting_id), event_pairs)
        self.assertIn(("task_approved", foundation_id), event_pairs)

    def test_reject_active_and_named_task(self) -> None:
        self.run_cli("init", "--name", "reject-flow")
        self.run_cli("new", "reject active task", "--max-minutes", "1")
        active_reject_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")
        active_reject = json.loads(self.run_cli("reject", "--by", "reviewer", "--note", "needs revision", "--json").stdout)
        self.assertEqual(active_reject["task_id"], active_reject_id)
        self.assertEqual(active_reject["approval"]["status"], "rejected")
        self.assertEqual(active_reject["approval"]["note"], "needs revision")
        rejected_task = json.loads((self.workdir / ".taskrail" / "tasks" / f"{active_reject_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(rejected_task["execution"]["state"], "rejected")
        self.assertEqual(rejected_task["approval"]["status"], "rejected")

        self.run_cli("new", "reject named task", "--max-minutes", "1")
        named_reject_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")
        self.run_cli("new", "active placeholder", "--max-minutes", "1")
        placeholder_id = self.active_task_id()
        named_reject = json.loads(self.run_cli("reject", "--task", named_reject_id, "--by", "reviewer", "--json").stdout)
        self.assertEqual(named_reject["task_id"], named_reject_id)
        self.assertEqual(named_reject["active_task_id"], placeholder_id)
        self.assertEqual(self.active_task_id(), placeholder_id)
        queue = json.loads(self.run_cli("queue", "status", "--json").stdout)
        completed_ids = {row["id"] for row in queue["groups"]["completed"]}
        self.assertIn(active_reject_id, completed_ids)
        self.assertIn(named_reject_id, completed_ids)

    def test_revise_active_and_named_task(self) -> None:
        self.run_cli("init", "--name", "revise-flow")
        self.run_cli("new", "revise active task", "--max-minutes", "1")
        active_revise_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")
        active_revise = json.loads(self.run_cli("revise", "--by", "reviewer", "--note", "one more pass", "--json").stdout)
        self.assertEqual(active_revise["task_id"], active_revise_id)
        self.assertEqual(active_revise["approval"]["status"], "revision_requested")
        self.assertEqual(active_revise["approval"]["note"], "one more pass")
        revised_task = json.loads((self.workdir / ".taskrail" / "tasks" / f"{active_revise_id}.json").read_text(encoding="utf-8"))
        self.assertEqual(revised_task["execution"]["state"], "revision_requested")
        self.assertEqual(revised_task["approval"]["status"], "revision_requested")
        dashboard = json.loads(self.run_cli("dashboard", "--json").stdout)
        self.assertIn("fresh proof", dashboard["next_action"])

        self.run_cli("new", "revise named task", "--max-minutes", "1")
        named_revise_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")
        self.run_cli("new", "active placeholder", "--max-minutes", "1")
        placeholder_id = self.active_task_id()
        named_revise = json.loads(self.run_cli("revise", "--task", named_revise_id, "--by", "reviewer", "--json").stdout)
        self.assertEqual(named_revise["task_id"], named_revise_id)
        self.assertEqual(named_revise["active_task_id"], placeholder_id)
        self.assertEqual(self.active_task_id(), placeholder_id)
        queue = json.loads(self.run_cli("queue", "status", "--json").stdout)
        runnable_ids = {row["id"] for row in queue["groups"]["runnable"]}
        self.assertIn(active_revise_id, runnable_ids)
        self.assertIn(named_revise_id, runnable_ids)

    def test_queue_plan_dry_orders_roles_excludes_blocked_and_does_not_execute(self) -> None:
        self.run_cli("init", "--name", "queue-plan")
        marker = self.workdir / "executed.txt"
        self.run_cli(
            "adapters",
            "add",
            "danger",
            "--command",
            f"{PY3} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('ran')\"",
        )

        self.run_cli("new", "foundation for blocked", "--max-minutes", "1")
        foundation_id = self.active_task_id()
        self.run_cli("new", "blocked reviewer", "--depends-on", foundation_id, "--role", "reviewer", "--max-minutes", "1")
        blocked_id = self.active_task_id()

        self.run_cli("new", "review work", "--role", "reviewer", "--max-minutes", "1")
        reviewer_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")

        self.run_cli("new", "build work", "--role", "builder", "--agent-command", f"{PY3} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('ran')\"", "--max-minutes", "1")
        builder_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")

        plan = json.loads(self.run_cli("queue", "plan", "--dry", "--json").stdout)
        self.assertTrue(plan["dry"])
        self.assertFalse(plan["will_execute"])
        self.assertTrue((self.workdir / ".taskrail" / "queue-plan.json").exists())
        self.assertFalse(marker.exists())
        ids = [item["task_id"] for item in plan["items"]]
        self.assertLess(ids.index(builder_id), ids.index(reviewer_id))
        self.assertNotIn(blocked_id, ids)
        builder_item = next(item for item in plan["items"] if item["task_id"] == builder_id)
        self.assertEqual(builder_item["expected_adapter"]["name"], "danger")
        self.assertFalse(builder_item["adapter_readiness"]["ready"])
        self.assertIn("queue dispatch is disabled by policy", builder_item["adapter_readiness"]["blocking_reasons"])
        self.assertTrue(builder_item["context"]["available"])
        self.assertEqual(builder_item["proof_requirement"], "proof_packet")
        self.assertFalse(builder_item["dependency_status"]["blocked"])

        missing_context_item = next(item for item in plan["items"] if item["task_id"] == foundation_id)
        self.assertFalse(missing_context_item["context"]["available"])
        dry_item = next(item for item in plan["items"] if item["task_id"] == reviewer_id)
        self.assertTrue(dry_item["adapter_readiness"]["ready"])

        text_plan = self.run_cli("queue", "plan", "--dry").stdout
        self.assertIn("not_ready", text_plan)
        self.assertIn("adapter_blocked: queue dispatch is disabled by policy", text_plan)

        self.run_cli("policy", "set", "--allow-queue-dispatch")
        ready_plan = json.loads(self.run_cli("queue", "plan", "--dry", "--json").stdout)
        ready_builder = next(item for item in ready_plan["items"] if item["task_id"] == builder_id)
        self.assertTrue(ready_builder["adapter_readiness"]["ready"])
        self.assertEqual(ready_builder["adapter_readiness"]["blocking_reasons"], [])

        self.run_cli("adapters", "add", "codex", "--command", "printf 'codex plan\\n'")
        self.run_cli("new", "model plan", "--role", "builder", "--agent-command", "printf 'codex plan\\n'", "--max-minutes", "1")
        model_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        model_plan = json.loads(self.run_cli("queue", "plan", "--dry", "--json").stdout)
        model_item = next(item for item in model_plan["items"] if item["task_id"] == model_task_id)
        self.assertEqual(model_item["expected_adapter"]["name"], "codex")
        self.assertFalse(model_item["adapter_readiness"]["ready"])
        self.assertTrue(model_item["adapter_readiness"]["bundle"]["required"])
        self.assertEqual(len(model_item["adapter_readiness"]["bundle"]["missing"]), 2)
        self.assertIn("model adapter input bundle is missing", model_item["adapter_readiness"]["blocking_reasons"])

    def test_queue_dispatch_dry_run_receipt_and_nondry_refusal(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch")
        self.run_cli("new", "dispatch dry task", "--max-minutes", "1")
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")

        blocked = self.run_cli("queue", "dispatch", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Non-dry queue dispatch is disabled by policy", blocked.stderr)

        dispatched = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
        self.assertEqual(dispatched["selected_task_id"], task_id)
        self.assertEqual(dispatched["adapter_mode"], "dry-run")
        self.assertEqual(dispatched["return_code"], 0)
        self.assertFalse(dispatched["will_execute_external_adapter"])
        self.assertIn("taskrail proof", dispatched["proof_next_hint"])
        receipt_path = Path(dispatched["receipt_path"])
        self.assertTrue(receipt_path.exists())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assert_queue_dispatch_receipt_schema_shape(receipt)
        self.assertEqual(receipt["selected_task_id"], task_id)
        self.assertEqual(receipt["return_code"], 0)
        self.assertEqual(self.read_state("task.json")["execution"]["state"], "checkpointed")

    def test_queue_dispatch_preflight_is_read_only(self) -> None:
        marker = self.workdir / "preflight-executed.txt"
        command = f"{PY3} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('ran')\""
        self.run_cli("init", "--name", "queue-dispatch-preflight")
        self.run_cli("new", "preflight configured adapter", "--agent-command", command, "--max-minutes", "1")
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "preflight-marker", "--command", command)

        blocked = self.run_cli("queue", "dispatch", "--preflight", "--json", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        blocked_json = json.loads(blocked.stdout)
        self.assert_preflight_schema_shape(blocked_json)
        self.assertEqual(blocked_json["selected_task_id"], task_id)
        self.assertFalse(blocked_json["would_dispatch"])
        self.assertIn("queue dispatch is disabled by policy", blocked_json["blocking_reasons"])
        self.assertFalse(marker.exists())
        self.assertFalse((self.workdir / ".taskrail" / "queue-dispatches").exists())

        self.run_cli("policy", "set", "--allow-queue-dispatch")
        ready = json.loads(self.run_cli("queue", "dispatch", "--preflight", "--json").stdout)
        self.assert_preflight_schema_shape(ready)
        self.assertTrue(ready["ready"])
        self.assertTrue(ready["would_dispatch"])
        self.assertEqual(ready["expected_adapter"]["name"], "preflight-marker")
        self.assertTrue(ready["context"]["available"])
        self.assertEqual(ready["proof_requirement"], "proof_packet")
        self.assertTrue(posix(ready["plan_path"]).endswith(".taskrail/queue-plan.json"))
        self.assertTrue(Path(ready["plan_path"]).exists())
        self.assertTrue(posix(ready["source_queue_path"]).endswith(".taskrail/queue.json"))
        self.assertFalse(marker.exists())
        self.assertFalse((self.workdir / ".taskrail" / "queue-dispatches").exists())

        text = self.run_cli("queue", "dispatch", "--preflight").stdout
        self.assertIn("preflight: ready", text)
        self.assertIn("plan: ", text)
        self.assertIn("would_dispatch: true", text)

        self.run_cli("proof")
        no_task = self.run_cli("queue", "dispatch", "--preflight", "--json", check=False)
        self.assertNotEqual(no_task.returncode, 0)
        no_task_json = json.loads(no_task.stdout)
        self.assert_preflight_schema_shape(no_task_json)
        self.assertFalse(no_task_json["ready"])
        self.assertTrue(posix(no_task_json["plan_path"]).endswith(".taskrail/queue-plan.json"))
        self.assertTrue(posix(no_task_json["source_queue_path"]).endswith(".taskrail/queue.json"))
        self.assertIn("no planned runnable tasks", no_task_json["blocking_reasons"])
        self.assertFalse((self.workdir / ".taskrail" / "queue-dispatches").exists())

    def test_queue_dispatch_preflight_blockers_are_visible(self) -> None:
        marker = self.workdir / "preflight-blocker-executed.txt"
        command = f"{PY3} -c \"from pathlib import Path; Path({str(marker)!r}).write_text('ran')\""
        self.run_cli("init", "--name", "queue-dispatch-preflight-blockers")
        self.run_cli("new", "missing context preflight", "--agent-command", command, "--max-minutes", "1")
        missing_context_task_id = self.active_task_id()
        self.run_cli("adapters", "add", "missing-context-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        missing_context = self.run_cli("queue", "dispatch", "--preflight", "--json", check=False)
        self.assertNotEqual(missing_context.returncode, 0)
        missing_context_json = json.loads(missing_context.stdout)
        self.assert_preflight_schema_shape(missing_context_json)
        self.assertEqual(missing_context_json["selected_task_id"], missing_context_task_id)
        self.assertFalse(missing_context_json["ready"])
        self.assertFalse(missing_context_json["context"]["available"])
        self.assertIn("context manifest is missing", missing_context_json["blocking_reasons"])
        missing_context_text = self.run_cli("queue", "dispatch", "--preflight", check=False).stdout
        self.assertIn("context manifest is missing", missing_context_text)
        self.assertFalse(marker.exists())
        self.assertFalse((self.workdir / ".taskrail" / "queue-dispatches").exists())

        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("proof")
        self.run_cli("new", "missing bundle preflight", "--agent-command", command, "--max-minutes", "1")
        model_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "codex", "--command", command)

        missing_bundle = self.run_cli("queue", "dispatch", "--preflight", "--json", check=False)
        self.assertNotEqual(missing_bundle.returncode, 0)
        missing_bundle_json = json.loads(missing_bundle.stdout)
        self.assert_preflight_schema_shape(missing_bundle_json)
        self.assertEqual(missing_bundle_json["selected_task_id"], model_task_id)
        self.assertEqual(missing_bundle_json["expected_adapter"]["name"], "codex")
        self.assertFalse(missing_bundle_json["ready"])
        self.assertTrue(missing_bundle_json["adapter_readiness"]["bundle"]["required"])
        self.assertEqual(len(missing_bundle_json["adapter_readiness"]["bundle"]["missing"]), 2)
        self.assertIn("model adapter input bundle is missing", missing_bundle_json["blocking_reasons"])
        missing_bundle_text = self.run_cli("queue", "dispatch", "--preflight", check=False).stdout
        self.assertIn("model adapter input bundle is missing", missing_bundle_text)
        self.assertFalse(marker.exists())
        self.assertFalse((self.workdir / ".taskrail" / "queue-dispatches").exists())

    def test_queue_dispatch_nondry_requires_configured_adapter_and_receipts(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-live")
        command = PY3 + " -c \"from pathlib import Path; Path('queue-dispatch-ran.txt').write_text('ran'); print('ran')\""
        self.run_cli("new", "dispatch configured adapter", "--agent-command", command, "--max-minutes", "1")
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        missing_adapter = self.run_cli("queue", "dispatch", "--json", check=False)
        self.assertNotEqual(missing_adapter.returncode, 0)
        self.assertIn("requires an explicit configured adapter", missing_adapter.stderr)
        self.assertFalse((self.workdir / "queue-dispatch-ran.txt").exists())

        self.run_cli("adapters", "add", "dispatch-marker", "--command", command)
        dispatched = json.loads(self.run_cli("queue", "dispatch", "--json").stdout)
        self.assert_queue_dispatch_receipt_schema_shape(dispatched)
        self.assertEqual(dispatched["selected_task_id"], task_id)
        self.assertEqual(dispatched["adapter_mode"], "configured-adapter")
        self.assertEqual(dispatched["adapter_name"], "dispatch-marker")
        self.assertEqual(dispatched["return_code"], 0)
        self.assertEqual(dispatched["status"], "completed")
        self.assertTrue(dispatched["will_execute_external_adapter"])
        self.assertIn(".taskrail/adapters.json", posix(dispatched["command_source"]))
        self.assertTrue(Path(dispatched["artifact_path"]).exists())
        self.assertTrue(Path(dispatched["run_meta_path"]).exists())
        self.assertIn("taskrail proof", dispatched["proof_next_hint"])
        receipt_path = Path(dispatched["receipt_path"])
        self.assertTrue(receipt_path.exists())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assert_queue_dispatch_receipt_schema_shape(receipt)
        self.assertEqual(receipt["adapter_name"], "dispatch-marker")
        self.assertEqual(receipt["return_code"], 0)
        self.assertEqual(receipt["artifact_path"], dispatched["artifact_path"])
        self.assertTrue((self.workdir / "queue-dispatch-ran.txt").exists())

    def test_queue_dispatch_nondry_model_adapter_requires_bundle(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-model")
        command = PY3 + " -c \"from pathlib import Path; print(Path('.taskrail/bundle/prompt.md').read_text()[:40])\""
        self.run_cli("new", "dispatch model adapter", "--agent-command", command, "--max-minutes", "1")
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "codex", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        missing_bundle = self.run_cli("queue", "dispatch", "--json", check=False)
        self.assertNotEqual(missing_bundle.returncode, 0)
        self.assertIn("requires an input bundle", missing_bundle.stderr)

        self.run_cli("bundle", "create")
        dispatched = json.loads(self.run_cli("queue", "dispatch", "--json").stdout)
        self.assertEqual(dispatched["selected_task_id"], task_id)
        self.assertEqual(dispatched["adapter_name"], "codex")
        self.assertEqual(dispatched["return_code"], 0)

    def test_queue_dispatch_no_proof_default(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-no-proof")
        command = PY3 + " -c \"print('ran')\""
        self.run_cli("new", "dispatch without proof", "--agent-command", command, "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "dispatch-print", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        dispatched = json.loads(self.run_cli("queue", "dispatch", "--json").stdout)
        self.assertFalse(dispatched["proof_requested"])
        self.assertFalse(dispatched["proof_ran"])
        self.assertIsNone(dispatched["proof_path"])
        self.assertEqual(dispatched["final_return_code"], 0)
        self.assertFalse((self.workdir / ".taskrail" / "proof.json").exists())

    def test_queue_dispatch_proof_success_does_not_approve_or_redispatch(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-proof")
        command = PY3 + " -c \"from pathlib import Path; Path('proof-marker.txt').write_text('ok'); print('ok')\""
        self.run_cli(
            "new",
            "dispatch with proof",
            "--agent-command",
            command,
            "--check-command",
            "test -s proof-marker.txt",
            "--max-minutes",
            "1",
        )
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "proof-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        dispatched = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)
        self.assertEqual(dispatched["selected_task_id"], task_id)
        self.assertTrue(dispatched["proof_requested"])
        self.assertTrue(dispatched["proof_ran"])
        self.assertEqual(dispatched["proof_return_code"], 0)
        self.assertTrue(Path(dispatched["proof_path"]).exists())
        self.assertEqual(dispatched["proof_policy_status"], "pass")
        self.assertEqual(dispatched["proof_failing_check_count"], 0)
        self.assertEqual(dispatched["approval_status"], "pending")
        self.assertEqual(dispatched["final_return_code"], 0)
        proof = self.read_state("proof.json")
        self.assertEqual(proof["approval"]["status"], "pending")

        queue_status = json.loads(self.run_cli("queue", "status", "--json").stdout)
        self.assertEqual(queue_status["counts"]["approval_waiting"], 1)
        self.assertEqual(queue_status["counts"]["runnable"], 0)
        no_runnable = self.run_cli("queue", "dispatch", "--proof", "--json", check=False)
        self.assertNotEqual(no_runnable.returncode, 0)
        self.assertIn("No planned runnable tasks", no_runnable.stderr)

    def test_queue_dispatch_proof_failure_returns_nonzero_and_keeps_pending_approval(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-proof-fail")
        command = PY3 + " -c \"print('ran')\""
        self.run_cli(
            "new",
            "dispatch with failing proof",
            "--agent-command",
            command,
            "--check-command",
            "sh -c 'echo fail >&2; exit 9'",
            "--max-minutes",
            "1",
        )
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "proof-fail", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        failed = self.run_cli("queue", "dispatch", "--proof", "--json", check=False)
        self.assertNotEqual(failed.returncode, 0)
        dispatched = json.loads(failed.stdout)
        self.assertEqual(dispatched["return_code"], 0)
        self.assertNotEqual(dispatched["final_return_code"], 0)
        self.assertTrue(dispatched["proof_ran"])
        self.assertEqual(dispatched["proof_policy_status"], "fail")
        self.assertGreater(dispatched["proof_failing_check_count"], 0)
        self.assertEqual(dispatched["approval_status"], "pending")
        proof = self.read_state("proof.json")
        self.assertEqual(proof["approval"]["status"], "pending")

    def test_queue_dispatch_notifications_and_dry_emit_payload(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-notifications")
        command = PY3 + " -c \"print('ran')\""
        self.run_cli(
            "new",
            "dispatch notification proof failure",
            "--agent-command",
            command,
            "--check-command",
            "sh -c 'echo fail >&2; exit 9'",
            "--max-minutes",
            "1",
        )
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "notify-fail", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        failed = self.run_cli("queue", "dispatch", "--proof", "--json", check=False)
        self.assertNotEqual(failed.returncode, 0)
        receipt = json.loads(failed.stdout)
        receipt_path = receipt["receipt_path"]

        notifications_path = self.workdir / ".taskrail" / "notifications.jsonl"
        rows = [json.loads(line) for line in notifications_path.read_text(encoding="utf-8").splitlines()]
        dispatch_rows = [row for row in rows if row["task_id"] == task_id and row["event"].startswith("queue_dispatch_")]
        events = [row["event"] for row in dispatch_rows]
        self.assertIn("queue_dispatch_started", events)
        self.assertIn("queue_dispatch_completed", events)
        self.assertIn("queue_dispatch_proof_failed", events)
        completed = next(row for row in dispatch_rows if row["event"] == "queue_dispatch_completed")
        self.assertEqual(completed["data"]["receipt_path"], receipt_path)
        self.assertEqual(completed["data"]["adapter_name"], "notify-fail")
        self.assertEqual(completed["data"]["return_code"], 0)
        self.assertNotEqual(completed["data"]["final_return_code"], 0)
        self.assertEqual(completed["data"]["proof_status"], "fail")

        emitted = json.loads(self.run_cli("notifications", "emit", "--dry").stdout)
        emitted_events = [row["event"] for row in emitted["events"] if row["task_id"] == task_id]
        self.assertIn("queue_dispatch_started", emitted_events)
        self.assertIn("queue_dispatch_completed", emitted_events)
        self.assertIn("queue_dispatch_proof_failed", emitted_events)
        emitted_completed = next(
            row
            for row in emitted["events"]
            if row["task_id"] == task_id and row["event"] == "queue_dispatch_completed"
        )
        self.assertEqual(emitted_completed["data"]["receipt_path"], receipt_path)

    def test_queue_dispatches_history_list_and_show(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-history")
        empty = json.loads(self.run_cli("queue", "dispatches", "list", "--json").stdout)
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["dispatches"], [])

        self.run_cli("new", "history dry dispatch", "--check-command", "true", "--max-minutes", "1")
        dry_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        dry_receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--proof", "--json").stdout)

        command = (
            PY3 + " -c \"from pathlib import Path; "
            "p=Path('history-count.txt'); "
            "n=int(p.read_text()) if p.exists() else 0; "
            "p.write_text(str(n+1)); print('ran')\""
        )
        self.run_cli("new", "history live dispatch", "--agent-command", command, "--check-command", "true", "--max-minutes", "1")
        live_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "history-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")
        live_receipt = json.loads(self.run_cli("queue", "dispatch", "--json").stdout)

        history = json.loads(self.run_cli("queue", "dispatches", "list", "--json").stdout)
        self.assertEqual(history["count"], 2)
        rows = history["dispatches"]
        self.assertEqual(rows[0]["receipt_path"], live_receipt["receipt_path"])
        self.assertEqual(rows[0]["selected_task_id"], live_task_id)
        self.assertEqual(rows[0]["adapter"], "history-marker")
        self.assertEqual(rows[0]["status"], "completed")
        self.assertEqual(rows[0]["final_return_code"], 0)
        self.assertIsNone(rows[0]["proof_status"])
        self.assertEqual(rows[1]["receipt_path"], dry_receipt["receipt_path"])
        self.assertEqual(rows[1]["selected_task_id"], dry_task_id)
        self.assertEqual(rows[1]["adapter"], "dry-run")

        shown_by_path = json.loads(
            self.run_cli("queue", "dispatches", "show", live_receipt["receipt_path"], "--json").stdout
        )
        self.assertEqual(shown_by_path["receipt"]["selected_task_id"], live_task_id)
        dispatch_id = Path(live_receipt["receipt_path"]).parent.name
        shown_by_id = json.loads(self.run_cli("queue", "dispatches", "show", dispatch_id, "--json").stdout)
        self.assertEqual(shown_by_id["receipt_path"], live_receipt["receipt_path"])
        self.assertEqual((self.workdir / "history-count.txt").read_text(encoding="utf-8"), "1")

    def test_queue_dispatches_history_filters(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-filters")
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        pass_command = PY3 + " -c \"from pathlib import Path; Path('pass-marker.txt').write_text('ok'); print('ok')\""
        self.run_cli(
            "new",
            "history proof pass",
            "--agent-command",
            pass_command,
            "--check-command",
            "test -s pass-marker.txt",
            "--max-minutes",
            "1",
        )
        pass_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "filter-pass", "--command", pass_command)
        pass_receipt = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)

        fail_command = PY3 + " -c \"print('fail')\""
        self.run_cli(
            "new",
            "history proof fail",
            "--agent-command",
            fail_command,
            "--check-command",
            "sh -c 'echo fail >&2; exit 9'",
            "--max-minutes",
            "1",
        )
        fail_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "filter-fail", "--command", fail_command)
        fail_result = self.run_cli("queue", "dispatch", "--proof", "--json", check=False)
        self.assertNotEqual(fail_result.returncode, 0)
        fail_receipt = json.loads(fail_result.stdout)

        none_command = PY3 + " -c \"print('none')\""
        self.run_cli("new", "history proof none", "--agent-command", none_command, "--max-minutes", "1")
        none_task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "filter-none", "--command", none_command)
        none_receipt = json.loads(self.run_cli("queue", "dispatch", "--json").stdout)

        by_task = json.loads(self.run_cli("queue", "dispatches", "list", "--task", none_task_id, "--json").stdout)
        self.assertEqual(by_task["count"], 1)
        self.assertEqual(by_task["dispatches"][0]["receipt_path"], none_receipt["receipt_path"])

        completed = json.loads(self.run_cli("queue", "dispatches", "list", "--status", "completed", "--json").stdout)
        self.assertEqual(completed["count"], 2)
        self.assertEqual([row["receipt_path"] for row in completed["dispatches"]], [none_receipt["receipt_path"], pass_receipt["receipt_path"]])

        failed = json.loads(self.run_cli("queue", "dispatches", "list", "--status", "failed", "--json").stdout)
        self.assertEqual(failed["count"], 1)
        self.assertEqual(failed["dispatches"][0]["receipt_path"], fail_receipt["receipt_path"])

        proof_pass = json.loads(self.run_cli("queue", "dispatches", "list", "--proof-status", "pass", "--json").stdout)
        self.assertEqual(proof_pass["count"], 1)
        self.assertEqual(proof_pass["dispatches"][0]["selected_task_id"], pass_task_id)

        proof_none = json.loads(self.run_cli("queue", "dispatches", "list", "--proof-status", "none", "--json").stdout)
        self.assertEqual(proof_none["count"], 1)
        self.assertEqual(proof_none["dispatches"][0]["selected_task_id"], none_task_id)

        combined = json.loads(
            self.run_cli(
                "queue",
                "dispatches",
                "list",
                "--task",
                fail_task_id,
                "--status",
                "failed",
                "--proof-status",
                "fail",
                "--json",
            ).stdout
        )
        self.assertEqual(combined["count"], 1)
        self.assertEqual(combined["dispatches"][0]["receipt_path"], fail_receipt["receipt_path"])

        empty = json.loads(self.run_cli("queue", "dispatches", "list", "--task", pass_task_id, "--proof-status", "none", "--json").stdout)
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["dispatches"], [])

    def test_queue_dispatches_text_summaries(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-text")
        empty = self.run_cli("queue", "dispatches", "list")
        self.assertIn("No queue dispatch receipts.", empty.stdout)

        command = (
            PY3 + " -c \"from pathlib import Path; "
            "Path('text-marker.txt').write_text('ok'); print('ok')\""
        )
        self.run_cli(
            "new",
            "text summary dispatch",
            "--agent-command",
            command,
            "--check-command",
            "test -s text-marker.txt",
            "--max-minutes",
            "1",
        )
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "text-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")
        receipt = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)

        filtered = self.run_cli("queue", "dispatches", "list", "--task", task_id, "--status", "completed", "--proof-status", "pass")
        self.assertIn(f"filters: task={task_id}, status=completed, proof=pass", filtered.stdout)
        self.assertIn("dispatches: 1", filtered.stdout)
        self.assertIn("adapter=text-marker", filtered.stdout)
        self.assertIn("status=completed", filtered.stdout)
        self.assertIn("proof=pass", filtered.stdout)

        empty_filtered = self.run_cli("queue", "dispatches", "list", "--task", task_id, "--proof-status", "none")
        self.assertIn("filters:", empty_filtered.stdout)
        self.assertIn("No queue dispatch receipts match filters.", empty_filtered.stdout)

        shown = self.run_cli("queue", "dispatches", "show", receipt["receipt_path"])
        self.assertIn("adapter: text-marker", shown.stdout)
        self.assertIn("status: completed", shown.stdout)
        self.assertIn("proof_status: pass", shown.stdout)
        self.assertIn("artifact_path:", shown.stdout)
        self.assertIn("proof_path:", shown.stdout)
        self.assertEqual((self.workdir / "text-marker.txt").read_text(encoding="utf-8"), "ok")

    def test_queue_dispatches_prune_dry_run_plan(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-prune")
        empty = json.loads(self.run_cli("queue", "dispatches", "prune", "--dry-run", "--keep", "2", "--json").stdout)
        self.assertEqual(empty["total_count"], 0)
        self.assertEqual(empty["kept_receipt_paths"], [])
        self.assertEqual(empty["prunable_receipt_paths"], [])
        self.assertFalse((self.workdir / ".taskrail" / "queue.json").exists())

        receipts: list[str] = []
        for index in range(3):
            self.run_cli("new", f"prune dispatch {index}", "--max-minutes", "1")
            self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
            receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
            receipts.append(receipt["receipt_path"])

        newer_first = list(reversed(receipts))
        no_prune = json.loads(self.run_cli("queue", "dispatches", "prune", "--dry-run", "--keep", "5", "--json").stdout)
        self.assertEqual(no_prune["total_count"], 3)
        self.assertEqual(no_prune["kept_receipt_paths"], newer_first)
        self.assertEqual(no_prune["prunable_receipt_paths"], [])

        plan = json.loads(self.run_cli("queue", "dispatches", "prune", "--dry-run", "--keep", "1", "--json").stdout)
        self.assertTrue(plan["dry_run"])
        self.assertFalse(plan["will_delete"])
        self.assertEqual(plan["kept_receipt_paths"], newer_first[:1])
        self.assertEqual(plan["prunable_receipt_paths"], newer_first[1:])
        for path in plan["prunable_receipt_paths"]:
            self.assertTrue(Path(path).exists())

        text = self.run_cli("queue", "dispatches", "prune", "--dry-run", "--keep", "1")
        self.assertIn("will_delete: false", text.stdout)
        self.assertIn("prunable: 2", text.stdout)
        self.assertIn(f"  keep {newer_first[0]}", text.stdout)
        self.assertIn(f"  prune {newer_first[1]}", text.stdout)

        refused = self.run_cli("queue", "dispatches", "prune", "--keep", "1", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("dry-run only", refused.stderr)

        negative = self.run_cli("queue", "dispatches", "prune", "--dry-run", "--keep", "-1", check=False)
        self.assertNotEqual(negative.returncode, 0)
        self.assertIn("--keep must be zero or greater", negative.stderr)

    def test_queue_dispatches_artifacts_path_helper(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-artifacts")
        command = (
            PY3 + " -c \"from pathlib import Path; "
            "p=Path('artifact-count.txt'); n=int(p.read_text()) if p.exists() else 0; "
            "p.write_text(str(n+1)); print('artifact')\""
        )
        self.run_cli(
            "new",
            "artifact path dispatch",
            "--agent-command",
            command,
            "--check-command",
            "test -s artifact-count.txt",
            "--max-minutes",
            "1",
        )
        task_id = self.active_task_id()
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "artifact-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")
        receipt = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)

        payload = json.loads(self.run_cli("queue", "dispatches", "artifacts", receipt["receipt_path"], "--json").stdout)
        self.assertEqual(payload["selected_task_id"], task_id)
        self.assertEqual(payload["adapter"], "artifact-marker")
        self.assertEqual(payload["paths"]["receipt_path"], receipt["receipt_path"])
        self.assertEqual(payload["paths"]["artifact_path"], receipt["artifact_path"])
        self.assertEqual(payload["paths"]["proof_path"], receipt["proof_path"])
        self.assertEqual(payload["paths"]["stdout_path"], receipt["stdout_path"])
        self.assertEqual(payload["paths"]["stderr_path"], receipt["stderr_path"])
        for value in payload["paths"].values():
            self.assertTrue(Path(value).exists())

        dispatch_id = Path(receipt["receipt_path"]).parent.name
        text = self.run_cli("queue", "dispatches", "artifacts", dispatch_id)
        self.assertIn(f"dispatch: {dispatch_id}", text.stdout)
        self.assertIn(f"artifact_path: {receipt['artifact_path']}", text.stdout)
        self.assertIn(f"proof_path: {receipt['proof_path']}", text.stdout)
        self.assertIn(f"stdout_path: {receipt['stdout_path']}", text.stdout)
        self.assertIn(f"stderr_path: {receipt['stderr_path']}", text.stdout)
        self.assertEqual((self.workdir / "artifact-count.txt").read_text(encoding="utf-8"), "1")

        self.run_cli("new", "dry dispatch without artifacts", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        dry_receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
        no_artifacts = self.run_cli("queue", "dispatches", "artifacts", dry_receipt["receipt_path"], check=False)
        self.assertNotEqual(no_artifacts.returncode, 0)
        self.assertIn("No artifact paths recorded", no_artifacts.stderr)

        missing = self.run_cli("queue", "dispatches", "artifacts", "dispatch-missing", check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Unknown queue dispatch receipt", missing.stderr)

    def test_queue_dispatches_verify_receipt_integrity(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-verify")
        command = (
            PY3 + " -c \"from pathlib import Path; "
            "p=Path('verify-count.txt'); n=int(p.read_text()) if p.exists() else 0; "
            "p.write_text(str(n+1)); print('verify')\""
        )
        self.run_cli(
            "new",
            "verify dispatch receipt paths",
            "--agent-command",
            command,
            "--check-command",
            "test -s verify-count.txt",
            "--max-minutes",
            "1",
        )
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "verify-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")
        receipt = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)

        verified = json.loads(self.run_cli("queue", "dispatches", "verify", receipt["receipt_path"], "--json").stdout)
        self.assertEqual(verified["status"], "pass")
        self.assertEqual(verified["missing_path_keys"], [])
        self.assertEqual({row["key"] for row in verified["checked_paths"]}, {"receipt_path", "artifact_path", "proof_path", "stdout_path", "stderr_path"})
        self.assertEqual((self.workdir / "verify-count.txt").read_text(encoding="utf-8"), "1")

        text = self.run_cli("queue", "dispatches", "verify", receipt["receipt_path"])
        self.assertIn("integrity: pass", text.stdout)
        self.assertIn("checked_paths: 5", text.stdout)

        Path(receipt["stdout_path"]).unlink()
        failed = self.run_cli("queue", "dispatches", "verify", receipt["receipt_path"], "--json", check=False)
        self.assertEqual(failed.returncode, 1)
        failed_payload = json.loads(failed.stdout)
        self.assertEqual(failed_payload["status"], "fail")
        self.assertEqual(failed_payload["missing_path_keys"], ["stdout_path"])

        self.run_cli("new", "dry verify receipt", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        dry_receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
        dry_verified = json.loads(self.run_cli("queue", "dispatches", "verify", dry_receipt["receipt_path"], "--json").stdout)
        self.assertEqual(dry_verified["status"], "pass")
        self.assertEqual(dry_verified["missing_path_keys"], [])
        self.assertEqual([row["key"] for row in dry_verified["checked_paths"]], ["receipt_path"])

    def test_queue_dispatches_export_receipt_bundle(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-export")
        command = PY3 + " -c \"from pathlib import Path; Path('export-marker.txt').write_text('ok'); print('export')\""
        self.run_cli(
            "new",
            "export dispatch receipt",
            "--agent-command",
            command,
            "--check-command",
            "test -s export-marker.txt",
            "--max-minutes",
            "1",
        )
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "export-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")
        receipt = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)

        exported = json.loads(self.run_cli("queue", "dispatches", "export", receipt["receipt_path"], "--json").stdout)
        export_path = Path(exported["export_path"])
        self.assertTrue(export_path.exists())
        self.assertEqual(export_path.parent, self.workdir / ".taskrail" / "exports")
        self.assertEqual(exported["integrity"]["status"], "pass")
        self.assertEqual(exported["export_sha256"], hashlib.sha256(export_path.read_bytes()).hexdigest())
        self.assertEqual(exported["manifest_path"], f".taskrail/exports/queue-dispatch-{Path(receipt['receipt_path']).parent.name}-manifest.json")
        self.assertGreaterEqual(exported["included_count"], 5)

        with tarfile.open(export_path, "r:gz") as bundle:
            names = set(bundle.getnames())
            manifest = json.loads(bundle.extractfile(exported["manifest_path"]).read().decode("utf-8"))  # type: ignore[union-attr]
        expected = {
            Path(receipt["receipt_path"]).relative_to(self.workdir).as_posix(),
            Path(receipt["proof_path"]).relative_to(self.workdir).as_posix(),
            Path(receipt["stdout_path"]).relative_to(self.workdir).as_posix(),
            Path(receipt["stderr_path"]).relative_to(self.workdir).as_posix(),
        }
        self.assertTrue(expected.issubset(names))
        self.assertIn(exported["manifest_path"], names)
        self.assertEqual(manifest["dispatch_id"], Path(receipt["receipt_path"]).parent.name)
        self.assertEqual(manifest["integrity_status"], "pass")
        self.assertEqual(manifest["missing_path_keys"], [])
        self.assertEqual(manifest["included_count"], exported["included_count"])
        self.assertEqual(manifest["included_files"], exported["included_files"])

        text = self.run_cli("queue", "dispatches", "export", receipt["receipt_path"])
        self.assertIn("export:", text.stdout)
        self.assertIn("sha256:", text.stdout)
        self.assertIn("included_files:", text.stdout)

        Path(receipt["stdout_path"]).unlink()
        failed = self.run_cli("queue", "dispatches", "export", receipt["receipt_path"], "--json", check=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("Cannot export dispatch receipt. Missing: stdout_path", failed.stderr)

        self.run_cli("new", "dry export receipt", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        dry_receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
        dry_exported = json.loads(self.run_cli("queue", "dispatches", "export", dry_receipt["receipt_path"], "--json").stdout)
        self.assertEqual(dry_exported["included_count"], 1)
        self.assertEqual(dry_exported["export_sha256"], hashlib.sha256(Path(dry_exported["export_path"]).read_bytes()).hexdigest())
        with tarfile.open(dry_exported["export_path"], "r:gz") as bundle:
            names = set(bundle.getnames())
            manifest = json.loads(bundle.extractfile(dry_exported["manifest_path"]).read().decode("utf-8"))  # type: ignore[union-attr]
        self.assertEqual(names, {Path(dry_receipt["receipt_path"]).relative_to(self.workdir).as_posix(), dry_exported["manifest_path"]})
        self.assertEqual(manifest["included_files"], [Path(dry_receipt["receipt_path"]).relative_to(self.workdir).as_posix()])

    def test_queue_dispatches_export_listing(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-export-list")
        empty = json.loads(self.run_cli("queue", "dispatches", "exports", "list", "--json").stdout)
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["exports"], [])
        self.assertIn("No queue dispatch export bundles.", self.run_cli("queue", "dispatches", "exports", "list").stdout)

        exported_paths = []
        dispatch_ids = []
        for index in range(2):
            self.run_cli("new", f"export list dry {index}", "--max-minutes", "1")
            self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
            receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
            exported = json.loads(self.run_cli("queue", "dispatches", "export", receipt["receipt_path"], "--json").stdout)
            exported_paths.append(exported["export_path"])
            dispatch_ids.append(Path(receipt["receipt_path"]).parent.name)

        listed = json.loads(self.run_cli("queue", "dispatches", "exports", "list", "--json").stdout)
        self.assertEqual(listed["count"], 2)
        self.assertEqual([row["export_path"] for row in listed["exports"]], list(reversed(exported_paths)))
        self.assertEqual([row["dispatch_id"] for row in listed["exports"]], list(reversed(dispatch_ids)))
        for row in listed["exports"]:
            self.assertTrue(row["filename"].startswith("queue-dispatch-"))
            self.assertTrue(row["filename"].endswith(".tar.gz"))
            self.assertGreater(row["size_bytes"], 0)
            self.assertIn("T", row["modified_at"])

        text = self.run_cli("queue", "dispatches", "exports", "list")
        self.assertIn("exports: 2", text.stdout)
        self.assertIn(f"dispatch={dispatch_ids[-1]}", text.stdout)
        self.assertIn(f"path={exported_paths[-1]}", text.stdout)

    def test_queue_dispatches_export_show(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-export-show")
        command = PY3 + " -c \"from pathlib import Path; Path('show-marker.txt').write_text('ok'); print('show')\""
        self.run_cli(
            "new",
            "show dispatch export",
            "--agent-command",
            command,
            "--check-command",
            "test -s show-marker.txt",
            "--max-minutes",
            "1",
        )
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("adapters", "add", "show-marker", "--command", command)
        self.run_cli("policy", "set", "--allow-queue-dispatch")
        receipt = json.loads(self.run_cli("queue", "dispatch", "--proof", "--json").stdout)
        exported = json.loads(self.run_cli("queue", "dispatches", "export", receipt["receipt_path"], "--json").stdout)
        export_path = Path(exported["export_path"])

        shown = json.loads(self.run_cli("queue", "dispatches", "exports", "show", export_path.name, "--json").stdout)
        self.assertEqual(shown["dispatch_id"], exported["dispatch_id"])
        self.assertEqual(shown["export_path"], exported["export_path"])
        self.assertEqual(shown["filename"], export_path.name)
        self.assertEqual(shown["sha256"], hashlib.sha256(export_path.read_bytes()).hexdigest())
        self.assertEqual(shown["manifest_path"], exported["manifest_path"])
        self.assertEqual(shown["included_count"], exported["included_count"])
        self.assertEqual(shown["manifest"]["dispatch_id"], exported["dispatch_id"])
        self.assertEqual(shown["manifest"]["integrity_status"], "pass")

        text = self.run_cli("queue", "dispatches", "exports", "show", exported["export_path"])
        self.assertIn(f"dispatch: {exported['dispatch_id']}", text.stdout)
        self.assertIn(f"export: {exported['export_path']}", text.stdout)
        self.assertIn("size:", text.stdout)
        self.assertIn(f"sha256: {shown['sha256']}", text.stdout)
        self.assertIn(f"manifest: {exported['manifest_path']}", text.stdout)
        self.assertIn(f"included_files: {exported['included_count']}", text.stdout)

        missing = self.run_cli("queue", "dispatches", "exports", "show", "missing.tar.gz", check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Unknown queue dispatch export", missing.stderr)

    def test_queue_dispatches_export_prune_dry_run_plan(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-export-prune")
        empty = json.loads(self.run_cli("queue", "dispatches", "exports", "prune", "--dry-run", "--keep", "2", "--json").stdout)
        self.assertEqual(empty["total_count"], 0)
        self.assertEqual(empty["kept_export_paths"], [])
        self.assertEqual(empty["prunable_export_paths"], [])

        export_paths = []
        for index in range(3):
            self.run_cli("new", f"export prune dry {index}", "--max-minutes", "1")
            self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
            receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
            exported = json.loads(self.run_cli("queue", "dispatches", "export", receipt["receipt_path"], "--json").stdout)
            export_paths.append(exported["export_path"])

        newer_first = list(reversed(export_paths))
        no_prune = json.loads(self.run_cli("queue", "dispatches", "exports", "prune", "--dry-run", "--keep", "5", "--json").stdout)
        self.assertEqual(no_prune["total_count"], 3)
        self.assertEqual(no_prune["kept_export_paths"], newer_first)
        self.assertEqual(no_prune["prunable_export_paths"], [])

        plan = json.loads(self.run_cli("queue", "dispatches", "exports", "prune", "--dry-run", "--keep", "1", "--json").stdout)
        self.assertTrue(plan["dry_run"])
        self.assertFalse(plan["will_delete"])
        self.assertEqual(plan["kept_export_paths"], newer_first[:1])
        self.assertEqual(plan["prunable_export_paths"], newer_first[1:])
        for path in plan["prunable_export_paths"]:
            self.assertTrue(Path(path).exists())

        text = self.run_cli("queue", "dispatches", "exports", "prune", "--dry-run", "--keep", "1")
        self.assertIn("will_delete: false", text.stdout)
        self.assertIn("prunable: 2", text.stdout)
        self.assertIn(f"  keep {newer_first[0]}", text.stdout)
        self.assertIn(f"  prune {newer_first[1]}", text.stdout)

        refused = self.run_cli("queue", "dispatches", "exports", "prune", "--keep", "1", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("dry-run only", refused.stderr)

        negative = self.run_cli("queue", "dispatches", "exports", "prune", "--dry-run", "--keep", "-1", check=False)
        self.assertNotEqual(negative.returncode, 0)
        self.assertIn("--keep must be zero or greater", negative.stderr)

    def test_queue_dispatches_export_delete_removes_bundle_only(self) -> None:
        self.run_cli("init", "--name", "queue-dispatch-export-delete")
        empty = json.loads(self.run_cli("queue", "dispatches", "exports", "deletions", "list", "--json").stdout)
        self.assertEqual(empty["count"], 0)
        self.assertEqual(empty["deletions"], [])
        self.assertIn(
            "No queue dispatch export deletion receipts.",
            self.run_cli("queue", "dispatches", "exports", "deletions", "list").stdout,
        )
        self.run_cli("new", "delete one dry export", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        receipt = json.loads(self.run_cli("queue", "dispatch", "--dry-run", "--json").stdout)
        exported = json.loads(self.run_cli("queue", "dispatches", "export", receipt["receipt_path"], "--json").stdout)
        export_path = Path(exported["export_path"])

        deleted = json.loads(
            self.run_cli(
                "queue",
                "dispatches",
                "exports",
                "delete",
                export_path.name,
                "--confirm-delete",
                "--json",
            ).stdout
        )
        self.assertTrue(deleted["deleted"])
        self.assertEqual(deleted["export_path"], str(export_path))
        self.assertEqual(deleted["dispatch_id"], exported["dispatch_id"])
        self.assertEqual(deleted["filename"], export_path.name)
        self.assertEqual(deleted["confirmed"], True)
        self.assertIn("deleted_at", deleted)
        self.assertIn("deletion_id", deleted)
        self.assertFalse(deleted["receipt_cleanup"])
        self.assertFalse(export_path.exists())
        self.assertTrue(Path(receipt["receipt_path"]).exists())
        delete_receipt_path = Path(deleted["receipt_path"])
        self.assertTrue(delete_receipt_path.exists())
        delete_receipt = json.loads(delete_receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(delete_receipt, deleted)

        events = [
            json.loads(line)
            for line in (self.workdir / ".taskrail" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        delete_events = [row for row in events if row["event"] == "queue_dispatch_export_deleted"]
        self.assertEqual(len(delete_events), 1)
        self.assertEqual(delete_events[0]["data"]["receipt_path"], deleted["receipt_path"])
        self.assertEqual(delete_events[0]["data"]["sha256"], deleted["sha256"])

        listed = json.loads(self.run_cli("queue", "dispatches", "exports", "deletions", "list", "--json").stdout)
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["deletions"][0]["deletion_id"], deleted["deletion_id"])
        self.assertEqual(listed["deletions"][0]["filename"], export_path.name)
        self.assertEqual(listed["deletions"][0]["dispatch_id"], exported["dispatch_id"])
        self.assertEqual(listed["deletions"][0]["receipt_path"], deleted["receipt_path"])
        text = self.run_cli("queue", "dispatches", "exports", "deletions", "list")
        self.assertIn("deletions: 1", text.stdout)
        self.assertIn(deleted["deletion_id"], text.stdout)
        self.assertIn(f"filename={export_path.name}", text.stdout)

        shown = json.loads(
            self.run_cli("queue", "dispatches", "exports", "deletions", "show", deleted["deletion_id"], "--json").stdout
        )
        self.assertEqual(shown["deletion_id"], deleted["deletion_id"])
        self.assertEqual(shown["filename"], export_path.name)
        self.assertEqual(shown["export_path"], str(export_path))
        self.assertEqual(shown["sha256"], deleted["sha256"])
        self.assertEqual(shown["receipt"], deleted)

        shown_by_path = json.loads(
            self.run_cli("queue", "dispatches", "exports", "deletions", "show", deleted["receipt_path"], "--json").stdout
        )
        self.assertEqual(shown_by_path["deletion_id"], deleted["deletion_id"])

        shown_text = self.run_cli("queue", "dispatches", "exports", "deletions", "show", deleted["deletion_id"])
        self.assertIn(f"deletion: {deleted['deletion_id']}", shown_text.stdout)
        self.assertIn(f"filename: {export_path.name}", shown_text.stdout)
        self.assertIn(f"receipt: {deleted['receipt_path']}", shown_text.stdout)

        missing_deletion = self.run_cli(
            "queue",
            "dispatches",
            "exports",
            "deletions",
            "show",
            "export-delete-missing",
            check=False,
        )
        self.assertNotEqual(missing_deletion.returncode, 0)
        self.assertIn("Unknown queue dispatch export deletion receipt", missing_deletion.stderr)

        path_text = self.run_cli("queue", "dispatches", "exports", "deletions", "path", deleted["deletion_id"])
        self.assertEqual(path_text.stdout.strip(), deleted["receipt_path"])
        path_json = json.loads(
            self.run_cli("queue", "dispatches", "exports", "deletions", "path", deleted["deletion_id"], "--json").stdout
        )
        self.assertEqual(path_json["deletion_id"], deleted["deletion_id"])
        self.assertEqual(path_json["receipt_path"], deleted["receipt_path"])
        missing_path = self.run_cli(
            "queue",
            "dispatches",
            "exports",
            "deletions",
            "path",
            "export-delete-missing",
            check=False,
        )
        self.assertNotEqual(missing_path.returncode, 0)
        self.assertIn("Unknown queue dispatch export deletion receipt", missing_path.stderr)

        missing = self.run_cli(
            "queue",
            "dispatches",
            "exports",
            "show",
            exported["export_path"],
            check=False,
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Unknown queue dispatch export", missing.stderr)

        policy = (REPO_ROOT / "docs" / "EXPORT-CLEANUP-POLICY.md").read_text(encoding="utf-8")
        self.assertIn("--confirm-delete", policy)
        self.assertIn("single named export tarball", policy)
        self.assertIn("never queue dispatch receipts", policy)

    def test_notification_adapter_registry_dry_emit_and_nondry_refusal(self) -> None:
        self.run_cli("init", "--name", "notification-adapters")
        self.run_cli("new", "emit local notifications", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")

        self.run_cli(
            "notifications",
            "add",
            "telegram",
            "--command",
            PY3 + " -c \"print('would send')\"",
            "--disabled",
        )
        adapters = json.loads(self.run_cli("notifications", "list", "--json").stdout)
        self.assertIn("telegram", adapters["adapters"])
        self.assertFalse(adapters["adapters"]["telegram"]["enabled"])
        self.assertTrue((self.workdir / ".taskrail" / "notification-adapters.json").exists())

        dry_emit = json.loads(self.run_cli("notifications", "emit", "--dry").stdout)
        self.assertTrue(dry_emit["dry"])
        self.assertGreaterEqual(dry_emit["event_count"], 2)
        self.assertIn("telegram", dry_emit["adapters"])
        self.assertEqual(dry_emit["enabled_adapters"], [])

        blocked = self.run_cli("notifications", "emit", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Outbound notification emission is disabled by policy", blocked.stderr)

    def test_notification_emit_cursor_and_delivery_receipt(self) -> None:
        self.run_cli("init", "--name", "notification-receipts")
        self.run_cli("new", "receipt notifications", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        self.run_cli("run", "--dry")
        self.run_cli("proof")

        first_dry = json.loads(self.run_cli("notifications", "emit", "--dry").stdout)
        self.assertGreaterEqual(first_dry["event_count"], 2)
        cursor = first_dry["cursor"]
        self.assertTrue(cursor)

        second_dry = json.loads(self.run_cli("notifications", "emit", "--dry", "--since", cursor).stdout)
        self.assertEqual(second_dry["event_count"], 0)
        self.assertEqual(second_dry["events"], [])
        self.assertEqual(second_dry["cursor"], cursor)

        self.run_cli(
            "notifications",
            "add",
            "local",
            "--command",
            PY3 + " -c \"import sys; data=sys.stdin.read(); print('sent', len(data))\"",
            "--enabled",
        )
        self.run_cli("policy", "set", "--allow-outbound-notifications")
        emitted = json.loads(self.run_cli("notifications", "emit").stdout)
        receipt_path = Path(emitted["receipt_path"])
        self.assertTrue(receipt_path.exists())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["cursor"], emitted["cursor"])
        self.assertGreaterEqual(receipt["event_count"], 2)
        self.assertEqual(receipt["deliveries"][0]["adapter"], "local")
        self.assertEqual(receipt["deliveries"][0]["return_code"], 0)
        self.assertIn("sent", receipt["deliveries"][0]["stdout"])

    def test_token_budget_is_passed_to_worker_and_enforced(self) -> None:
        worker = (
            PY3 + " -c \"import os, json; "
            "open(os.environ['TASKRAIL_USAGE_FILE'], 'w').write(json.dumps({'tokens': 600})); "
            "print('remaining', os.environ['TASKRAIL_MAX_TOKENS'])\""
        )
        self.init_task_with_context("spend tokens", "--agent-command", worker, "--max-tokens", "1000", "--max-minutes", "1")
        self.run_cli("run", "--adapter", "shell")
        task = self.read_state("task.json")
        self.assertEqual(task["execution"]["tokens_used"], 600)
        self.assertEqual(task["execution"]["last_run"]["tokens"], 600)
        stdout = Path(task["execution"]["last_run"]["stdout_path"]).read_text(encoding="utf-8")
        self.assertIn("remaining 1000", stdout)

        self.run_cli("run", "--adapter", "shell")
        task = self.read_state("task.json")
        self.assertEqual(task["execution"]["tokens_used"], 1200)
        stdout = Path(task["execution"]["last_run"]["stdout_path"]).read_text(encoding="utf-8")
        self.assertIn("remaining 400", stdout)

        refused = self.run_cli("run", "--adapter", "shell", check=False)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("token budget exhausted", refused.stdout)
        task = self.read_state("task.json")
        self.assertEqual(task["execution"]["state"], "blocked")
        self.assertEqual(task["execution"]["tokens_used"], 1200)

    def test_worker_utf8_output_is_captured(self) -> None:
        # bytes like 0x9d (inside the UTF-8 for a right double quote) crashed cp1252 decoding on Windows
        worker = PY3 + " -c \"import sys; sys.stdout.buffer.write('done \\u201dok\\u201d'.encode('utf-8'))\""
        self.init_task_with_context("utf8 worker", "--agent-command", worker, "--max-minutes", "1")
        self.run_cli("run", "--adapter", "shell")
        task = self.read_state("task.json")
        self.assertEqual(task["execution"]["state"], "checkpointed")
        stdout = Path(task["execution"]["last_run"]["stdout_path"]).read_text(encoding="utf-8")
        self.assertIn("\u201dok\u201d", stdout)

    def test_idle_looping_blocked_and_killed_states(self) -> None:
        self.init_task_with_context(
            "detect no progress",
            "--agent-command",
            ":",
            "--max-minutes",
            "1",
            "--max-no-progress-checkpoints",
            "2",
        )
        self.run_cli("run", "--adapter", "shell")
        looping = self.run_cli("run", "--adapter", "shell", check=False)
        self.assertEqual(looping.returncode, 2)
        self.assertEqual(self.read_state("task.json")["execution"]["state"], "looping")

        with tempfile.TemporaryDirectory() as other:
            self.workdir = Path(other)
            self.init_task_with_context(
                "detect blocked",
                "--agent-command",
                "sh -c 'echo nope >&2; exit 7'",
                "--max-minutes",
                "1",
            )
            blocked = self.run_cli("run", "--adapter", "shell", check=False)
            self.assertEqual(blocked.returncode, 2)
            self.assertEqual(self.read_state("task.json")["execution"]["state"], "blocked")

        with tempfile.TemporaryDirectory() as other:
            self.workdir = Path(other)
            self.init_task_with_context(
                "kill timeout",
                "--agent-command",
                PY3 + " -c \"import time; time.sleep(1)\"",
                "--max-minutes",
                "0.001",
            )
            killed = self.run_cli("run", "--adapter", "shell", check=False)
            self.assertEqual(killed.returncode, 2)
            self.assertEqual(self.read_state("task.json")["execution"]["state"], "killed")

    def test_proof_policy_required_passes_and_pending_manual(self) -> None:
        self.init_task_with_context(
            "policy pass",
            "--check-command",
            "true",
            "--optional-check",
            "manual review",
            "--max-minutes",
            "1",
        )
        self.run_cli("policy", "set", "--required-acceptance-passes", "1")
        self.run_cli("run", "--dry")
        self.run_cli("proof", "--check-acceptance", "--strict")
        proof = self.read_state("proof.json")
        self.assertEqual(proof["policy"]["status"], "pass")

        self.run_cli("policy", "set", "--required-acceptance-passes", "2")
        failed = self.run_cli("proof", "--check-acceptance", "--strict", check=False)
        self.assertNotEqual(failed.returncode, 0)
        proof = self.read_state("proof.json")
        self.assertEqual(proof["policy"]["status"], "fail")

        self.run_cli("policy", "set", "--required-acceptance-passes", "1", "--disallow-pending-manual-checks")
        failed_pending = self.run_cli("proof", "--check-acceptance", "--strict", check=False)
        self.assertNotEqual(failed_pending.returncode, 0)
        proof = self.read_state("proof.json")
        self.assertEqual(proof["policy"]["observed"]["pending_manual_checks"], 1)

        explain = self.run_cli("policy", "explain", "--json", check=False)
        explain_json = json.loads(explain.stdout)
        self.assertTrue(explain_json["approval_blocked"])
        self.assertGreater(len(explain_json["failures"]), 0)

    def test_policy_can_disable_shell_escape_hatch(self) -> None:
        self.init_task_with_context(
            "disable shell",
            "--agent-command",
            "printf 'should not run\\n'",
            "--max-minutes",
            "1",
        )
        self.run_cli("policy", "set", "--disallow-shell-adapter")
        blocked = self.run_cli("run", "--adapter", "shell", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Shell adapter is disabled", blocked.stderr)

        self.run_cli("adapters", "add", "safe-printf", "--command", "printf 'named adapter\\n'")
        self.run_cli("run", "--adapter", "safe-printf")
        self.assertEqual(self.read_state("task.json")["execution"]["state"], "checkpointed")

    def test_bundle_create_check_and_model_adapter_requires_bundle(self) -> None:
        self.init_task_with_context(
            "model adapter contract",
            "--check-command",
            "test -s .taskrail/bundle/prompt.md",
            "--max-minutes",
            "1",
        )
        self.run_cli(
            "adapters",
            "add",
            "codex",
            "--command",
            PY3 + " -c \"from pathlib import Path; print(Path('.taskrail/bundle/prompt.md').read_text()[:80])\"",
        )
        missing_bundle = self.run_cli("run", "--adapter", "codex", check=False)
        self.assertNotEqual(missing_bundle.returncode, 0)
        self.assertIn("requires an input bundle", missing_bundle.stderr)

        self.run_cli("bundle", "create")
        self.run_cli("bundle", "check")
        show = self.run_cli("bundle", "show", "--json")
        show_json = json.loads(show.stdout)
        self.assertIn("TaskRail Adapter Input", show_json["prompt"])
        self.assertEqual(show_json["manifest"]["goal"], "model adapter contract")
        manifest = json.loads((self.workdir / ".taskrail" / "bundle" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["task_id"], self.read_state("task.json")["id"])
        self.assertTrue((self.workdir / ".taskrail" / "bundle" / "prompt.md").exists())

        self.run_cli("run", "--adapter", "codex")
        self.assertEqual(self.read_state("task.json")["execution"]["state"], "checkpointed")

    def test_dry_model_adapter_templates(self) -> None:
        self.init_task_with_context("dry model adapters", "--max-minutes", "1")
        self.run_cli("bundle", "create")
        for name in ("codex", "gemini", "local-agent"):
            template = self.run_cli("adapters", "template", name, "--dry")
            self.assertIn(name, template.stdout)
            self.run_cli("adapters", "template", name, "--dry", "--install")
            self.run_cli("run", "--adapter", name)
            self.assertEqual(self.read_state("task.json")["execution"]["state"], "checkpointed")

        blocked = self.run_cli("adapters", "template", "codex", check=False)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("Live adapter templates are disabled", blocked.stderr)
        self.run_cli("policy", "set", "--allow-live-adapter-templates")
        live_template = self.run_cli("adapters", "template", "codex")
        self.assertIn("codex exec", live_template.stdout)

    def test_live_adapter_template_install_writes_activation_receipt(self) -> None:
        self.init_task_with_context("live adapter receipt", "--max-minutes", "1")
        self.run_cli("policy", "set", "--allow-live-adapter-templates")
        no_bundle = self.run_cli("adapters", "template", "codex", "--install", check=False)
        self.assertNotEqual(no_bundle.returncode, 0)
        self.assertIn("requires a bundle manifest hash", no_bundle.stderr)

        self.run_cli("bundle", "create")
        installed = self.run_cli("adapters", "template", "codex", "--install")
        self.assertIn("activation receipt", installed.stdout)
        adapters = json.loads(self.run_cli("adapters", "list", "--json").stdout)
        receipt_path = Path(adapters["adapters"]["codex"]["activation_receipt_path"])
        self.assertTrue(receipt_path.exists())
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        self.assertEqual(receipt["adapter"], "codex")
        self.assertIn("codex exec", receipt["command"])
        self.assertTrue(receipt["bundle_manifest_sha256"])
        self.assertIn("Credentials stay outside TaskRail", receipt["credentials_reminder"])

    def test_adapter_readiness_reports_policy_bundle_and_unknown(self) -> None:
        self.init_task_with_context("adapter readiness", "--max-minutes", "1")
        self.run_cli("bundle", "create")
        self.run_cli("adapters", "template", "codex", "--dry", "--install")
        self.run_cli("policy", "set", "--allow-queue-dispatch")

        ready = json.loads(self.run_cli("adapters", "readiness", "codex", "--json").stdout)
        self.assertTrue(ready["ready"])
        self.assertTrue(ready["configured"])
        self.assertTrue(ready["bundle"]["required"])
        self.assertTrue(ready["bundle"]["ready"])
        self.assertEqual(ready["bundle"]["missing"], [])
        self.assertTrue(ready["policy"]["allow_queue_dispatch"])
        self.assertIn(".taskrail/adapters.json", posix(ready["command_source"]))

        text = self.run_cli("adapters", "readiness", "codex").stdout
        self.assertIn("status: ready", text)
        self.assertIn("blocking reasons: none", text)

        self.run_cli("new", "missing bundle model readiness", "--max-minutes", "1")
        self.run_cli("context", "--repo", str(REPO_ROOT), "--max-file-bytes", "1000000")
        missing_bundle = self.run_cli("adapters", "readiness", "codex", "--json", check=False)
        self.assertNotEqual(missing_bundle.returncode, 0)
        missing = json.loads(missing_bundle.stdout)
        self.assertFalse(missing["ready"])
        self.assertEqual(len(missing["bundle"]["missing"]), 2)
        self.assertIn("model adapter input bundle is missing", missing["blocking_reasons"])

        unknown = self.run_cli("adapters", "readiness", "unknown", "--json", check=False)
        self.assertNotEqual(unknown.returncode, 0)
        unknown_json = json.loads(unknown.stdout)
        self.assertFalse(unknown_json["configured"])
        self.assertIn("adapter is not configured", unknown_json["blocking_reasons"])

    def test_failing_acceptance_check_points_to_artifacts(self) -> None:
        self.init_task_with_context(
            "failing acceptance",
            "--check-command",
            "sh -c 'echo fail >&2; exit 9'",
            "--max-minutes",
            "1",
        )
        self.run_cli("run", "--dry")
        strict = self.run_cli("proof", "--check-acceptance", "--strict", check=False)
        self.assertNotEqual(strict.returncode, 0)
        review = self.run_cli("review", "--json", check=False)
        review_json = json.loads(review.stdout)
        failure = review_json["failures"][0]
        self.assertTrue(Path(failure["stderr_path"]).exists())
        refused = self.run_cli("approve", "--by", "reviewer", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("failing check", refused.stderr)

    def test_version_flag_prints_the_installed_version(self) -> None:
        from taskrail import __version__
        self.assertEqual(self.run_cli("--version").stdout.strip(), f"taskrail {__version__}")


if __name__ == "__main__":
    unittest.main()
