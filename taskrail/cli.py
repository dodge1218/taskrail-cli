from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import io
import sys
import json
import os
import platform
import re
import shutil
import shlex
import subprocess
import tarfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import authorization, boundary, checkoutput, isolation, money, profiles, redact, usagefile, verdict, verify, writers


STATE_DIR = ".taskrail"
TASK_SPEC = "task.json"
TASKS_DIR = "tasks"
TASK_ARTIFACTS_DIR = "task-artifacts"
ACTIVE_TASK_FILE = "active-task"
CONTEXT_MANIFEST = "context.json"
EVENT_LOG = "events.jsonl"
NOTIFICATIONS_LOG = "notifications.jsonl"
DEFAULT_CHECK_TIMEOUT_SECONDS = 900
NOTIFICATION_ADAPTERS_FILE = "notification-adapters.json"
NOTIFICATION_DELIVERIES_DIR = "notification-deliveries"
PROOF_PACKET = "proof.json"
QUEUE_FILE = "queue.json"
QUEUE_PLAN_FILE = "queue-plan.json"
QUEUE_DISPATCHES_DIR = "queue-dispatches"
EXPORT_DELETIONS_DIR = "export-deletions"
EXPORTS_DIR = "exports"
ARTIFACTS_DIR = "artifacts"
ADAPTERS_FILE = "adapters.json"
POLICY_FILE = "policy.json"
BUNDLE_DIR = "bundle"
BUNDLE_MANIFEST = "bundle/manifest.json"
BUNDLE_PROMPT = "bundle/prompt.md"
ADAPTER_ACTIVATIONS_DIR = "adapter-activations"

DEFAULT_PROOF_POLICY = {
    "required_acceptance_passes": 0,
    "allow_pending_manual_checks": True,
    "allow_shell_adapter": True,
    "allow_live_adapter_templates": False,
    "dependency_gate": "verified",  # 0.2.0: was "proof_ready" (a proof packet existing is not verification)
    "allow_outbound_notifications": False,
    "allow_queue_dispatch": False,
}

WORKER_ROLES = {"builder", "verifier", "reviewer", "checkpointer"}
WORKER_ROLE_ORDER = {"builder": 0, "verifier": 1, "reviewer": 2, "checkpointer": 3}
DEPENDENCY_GATES = {"verified", "proof_ready", "approved"}

DEFAULT_EXCLUDED_DIRS = {
    ".git",
    STATE_DIR,
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "build",
    ".next",
    "__pycache__",
    "secrets",
    "outputs/private",
}

DEFAULT_EXCLUDED_SUFFIXES = {
    ".pyc",
    ".sqlite",
    ".db",
    ".log",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def state_path(root: Path, *parts: str) -> Path:
    return root / STATE_DIR / Path(*parts)


def task_artifact_dir(root: Path, task_id: str | None = None) -> Path:
    return state_path(root, TASK_ARTIFACTS_DIR, task_id or active_task_id(root))


def task_artifact_path(root: Path, name: str, task_id: str | None = None) -> Path:
    return task_artifact_dir(root, task_id) / name


def active_or_legacy_artifact_path(root: Path, name: str) -> Path:
    active_path = task_artifact_path(root, name)
    return active_path if active_path.exists() else state_path(root, name)


def _load_state_json(path: Path) -> dict[str, Any]:
    """Read a state file. A file that is not valid JSON (damaged, edited by hand, or hostile: 100000 nested brackets) is a
    refusal with the file's name, not a traceback; nothing proceeds on a state file that cannot be read.
    Every read of a stored task comes through here, so this is also where a task file that holds another task is refused."""
    end = time.monotonic() + (0.5 if os.name == "nt" else 0)
    try:
        while True:
            try:
                data = json.loads(verify._patiently(path, lambda: path.read_text(encoding="utf-8")))
                break
            except ValueError:  # Windows: it may be in the middle of being written in place (verify._replace); look again briefly
                if time.monotonic() >= end:
                    raise
                time.sleep(0.02)
    except (ValueError, RecursionError):
        raise SystemExit(f"State file is not valid JSON and was not used: {path} (damaged, or nested too deeply to read). Restore it from a copy, or remove it if it can be regenerated.")
    if path.parent.name == TASKS_DIR and path.parent.parent.name == STATE_DIR:
        _same_task(data, path.stem, path)
    return data


def _same_task(task: Any, task_id: str, path: Path) -> None:
    """The task that was chosen must be the one that was read: a decision about one task must never land on another."""
    found = task.get("id") if isinstance(task, dict) else None
    if found != task_id:
        raise SystemExit(f"Task file {path} holds task {found!r}, not {task_id}, and was not used. Restore the file of task {task_id} from a copy.")


def read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        hint = {"context.json": " (run `taskrail context --repo .` first)", "proof.json": " (run `taskrail proof` first)", "task.json": " (run `taskrail new` first)"}.get(path.name, "")
        raise SystemExit(f"Missing required file: {path}{hint}")
    return _load_state_json(path)


def read_json_optional(path: Path, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if not path.exists():
        return default or {}
    return _load_state_json(path)


def write_json(path: Path, data: dict[str, Any]) -> None:
    verify._atomic_write(path, data, in_place=True)


def mirror_file(source: Path, destination: Path) -> None:
    verify._replace(destination, lambda p: shutil.copy2(source, p), in_place=True)


def mirror_dir(source: Path, destination: Path) -> None:
    if destination.exists():
        shutil.rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, destination)


def remove_generated_mirror(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def sync_active_artifact_mirrors(root: Path, task_id: str) -> None:
    for name in (CONTEXT_MANIFEST, PROOF_PACKET):
        source = task_artifact_path(root, name, task_id)
        destination = state_path(root, name)
        if source.exists():
            mirror_file(source, destination)
        else:
            remove_generated_mirror(destination)

    source_bundle = task_artifact_path(root, BUNDLE_DIR, task_id)
    destination_bundle = state_path(root, BUNDLE_DIR)
    if source_bundle.exists():
        mirror_dir(source_bundle, destination_bundle)
    else:
        remove_generated_mirror(destination_bundle)

    source_artifacts = task_artifact_path(root, ARTIFACTS_DIR, task_id)
    destination_artifacts = state_path(root, ARTIFACTS_DIR)
    if source_artifacts.exists():
        mirror_dir(source_artifacts, destination_artifacts)
    else:
        remove_generated_mirror(destination_artifacts)


def append_event(root: Path, event: str, data: dict[str, Any] | None = None) -> None:
    log_path = state_path(root, EVENT_LOG)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "timestamp": utc_now(),
        "event": event,
        "data": data or {},
    }
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def append_notification(root: Path, event: str, task_id: str, data: dict[str, Any] | None = None) -> None:
    log_path = state_path(root, NOTIFICATIONS_LOG)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "timestamp": utc_now(),
        "event": event,
        "task_id": task_id,
        "data": data or {},
    }
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def read_notifications(root: Path) -> list[dict[str, Any]]:
    log_path = state_path(root, NOTIFICATIONS_LOG)
    if not log_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def notification_cursor(event: dict[str, Any]) -> str:
    encoded = json.dumps(event, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def notifications_since(events: list[dict[str, Any]], cursor: str | None) -> list[dict[str, Any]]:
    if not cursor:
        return events
    for index, event in enumerate(events):
        if notification_cursor(event) == cursor:
            return events[index + 1 :]
    return events


def read_events(root: Path) -> list[dict[str, Any]]:
    log_path = state_path(root, EVENT_LOG)
    if not log_path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def current_root() -> Path:
    root = Path.cwd().resolve()
    copy = os.environ.get("TASKRAIL_PROJECT_COPY")
    if copy and root.is_relative_to(Path(copy).resolve()):
        raise SystemExit("This worker works on a private copy of the project, because another task is running there. TaskRail's records are only in the project "
                         "itself: finish the declared files; TaskRail delivers them and is used again after this run.")
    return root


def active_task_id(root: Path) -> str:
    pointer = state_path(root, ACTIVE_TASK_FILE)
    if pointer.exists():
        task_id = pointer.read_text(encoding="utf-8").strip()
        if task_id:
            return task_id
    legacy_task = state_path(root, TASK_SPEC)
    if legacy_task.exists():
        task = read_json(legacy_task)
        task_id = task.get("id")
        if task_id:
            set_active_task(root, task_id)
            write_task(root, task)
            return task_id
    raise SystemExit("No active task. Run: taskrail new \"<goal>\"")


def task_file_path(root: Path, task_id: str | None = None) -> Path:
    task_id = task_id or active_task_id(root)
    try:
        verify.check_task_id(task_id)
    except ValueError as exc:
        raise SystemExit(str(exc))
    return state_path(root, TASKS_DIR, f"{task_id}.json")


def set_active_task(root: Path, task_id: str) -> None:
    with writers.active_lock(state_path(root)):
        verify._replace(state_path(root, ACTIVE_TASK_FILE), lambda p: p.write_text(task_id + "\n", encoding="utf-8"), in_place=True)


def select_task(root: Path, task_id: str) -> None:
    """Make a stored task the active one. Its own file is only read: a run or proof of it may be about to store something newer."""
    with writers.active_lock(state_path(root)):
        write_json(state_path(root, TASK_SPEC), read_json(task_file_path(root, task_id)))
        set_active_task(root, task_id)
        sync_active_artifact_mirrors(root, task_id)


def is_active(root: Path, task_id: str) -> bool:
    """False also when no task is active any more: a finished run must still be told and stored."""
    try:
        return active_task_id(root) == task_id
    except SystemExit:
        return False


def mirror_active(root: Path, task_id: str, name: str, source: Path | None = None, data: dict[str, Any] | None = None) -> None:
    """Refresh one of the copies at the top of the state folder, which belong to the active task only."""
    with writers.active_lock(state_path(root)):
        if is_active(root, task_id):
            if data is not None:
                write_json(state_path(root, name), data)
            elif source and source.is_dir():
                mirror_dir(source, state_path(root, name))
            elif source:
                mirror_file(source, state_path(root, name))


def one_at_a_time(command):
    """For commands that read a task, work and store it again: only one of them at a time per task, or the slower one would bring back the
    older run and its token count. `args.locked_task` is the task."""
    @functools.wraps(command)
    def locked(args: argparse.Namespace) -> int:
        root = current_root()
        ensure_initialized(root)
        task_id = getattr(args, "task_id", None) or read_task(root)["id"]
        task_file_path(root, task_id)  # refuses an invalid id
        with writers.task_lock(state_path(root), task_id):
            args.locked_task = task_id
            return command(args)
    return locked


def read_task(root: Path) -> dict[str, Any]:
    path = task_file_path(root)
    if path.exists():
        return read_json(path)
    legacy_task = state_path(root, TASK_SPEC)
    if legacy_task.exists():
        task = read_json(legacy_task)
        _same_task(task, path.stem, legacy_task)
        write_task(root, task)
        return task
    raise SystemExit(f"Missing active task file: {path}")


def save_task(root: Path, task: dict[str, Any]) -> None:
    """Store a task without making it the active one: while its worker runs, another command may have selected another task."""
    pointer = state_path(root, ACTIVE_TASK_FILE)
    write_json(task_file_path(root, task["id"]), task)
    with writers.active_lock(state_path(root)):
        active = pointer.read_text(encoding="utf-8").strip() if pointer.exists() else ""
        if not active:
            write_task(root, task)
        elif active == task["id"]:  # the copy at the top of the state folder; never the pointer itself
            write_json(state_path(root, TASK_SPEC), task)


def task_manifest_path(root: Path, task: dict[str, Any]) -> Path:
    """This task's own context manifest. The copy at the top of the state folder belongs to the active task only."""
    own, top = task_artifact_path(root, CONTEXT_MANIFEST, task["id"]), state_path(root, CONTEXT_MANIFEST)
    with writers.active_lock(state_path(root)):
        if not own.exists() and active_task_id(root) == task["id"] and top.exists():  # made by an older version: give the task its own, before another task's takes that place
            own.parent.mkdir(parents=True, exist_ok=True)
            mirror_file(top, own)
    return own  # also when it is missing: the copy at the top may be another task's by the time it is read


def write_task(root: Path, task: dict[str, Any]) -> None:
    task_id = task["id"]
    write_json(task_file_path(root, task_id), task)
    with writers.active_lock(state_path(root)):
        write_json(state_path(root, TASK_SPEC), task)
        set_active_task(root, task_id)


def list_tasks(root: Path) -> list[dict[str, Any]]:
    tasks_dir = state_path(root, TASKS_DIR)
    if not tasks_dir.exists():
        return []
    tasks: list[dict[str, Any]] = []
    for path in sorted(tasks_dir.glob("*.json")):
        task = read_json(path)
        tasks.append(task)
    return tasks


def task_dependency_blockers(root: Path, task: dict[str, Any], policy: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    policy = policy or read_proof_policy(root)
    dependency_gate = policy.get("dependency_gate", "verified")
    blockers: list[dict[str, Any]] = []
    for dependency_id in task.get("dependencies", []):
        dependency_path = task_file_path(root, dependency_id)
        if not dependency_path.exists():
            blockers.append(
                {
                    "task_id": dependency_id,
                    "required": dependency_gate,
                    "state": "missing",
                    "approval": None,
                    "reason": "dependency task is missing",
                }
            )
            continue

        dependency = read_json(dependency_path)
        state = dependency.get("execution", {}).get("state")
        approval = dependency.get("approval", {}).get("status")
        if dependency_gate == "approved":
            blocked = approval != "approved" or bool(verify.approval_problems(state_path(root), root, dependency, dependency.get("approval", {}), policy))
            reason = "dependency is not approved (or its approval is stale)"
        elif dependency_gate == "verified":
            vs = verify.current_state(state_path(root), root, dependency, policy)
            blocked = vs["status"] != "verified" or not vs["fresh"]
            reason = f"dependency is not verified ({vs['status']}{'' if vs['fresh'] else ', stale'}: {'; '.join(vs['reasons'][:2]) or 'no evidence'})"
        else:
            blocked = state not in {"proof_ready", "approved"} and approval != "approved"
            reason = "dependency is not proof_ready"

        if blocked:
            blockers.append(
                {
                    "task_id": dependency_id,
                    "required": dependency_gate,
                    "state": state,
                    "approval": approval,
                    "reason": reason,
                }
            )
    return blockers


def enforce_dependency_gate(root: Path, task: dict[str, Any]) -> None:
    blockers = task_dependency_blockers(root, task)
    if not blockers:
        return
    append_notification(root, "task_blocked", task["id"], {"blocked_by": blockers})
    details = ", ".join(
        f"{blocker['task_id']} ({blocker['reason']}; state={blocker.get('state') or '-'}; "
        f"approval={blocker.get('approval') or '-'})"
        for blocker in blockers
    )
    raise SystemExit(f"Run refused. Dependency gate blocked: {details}")


def task_queue_row(root: Path, task: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    blockers = task_dependency_blockers(root, task, policy)
    state = task.get("execution", {}).get("state")
    approval = task.get("approval", {}).get("status")
    if approval in {"approved", "rejected"} or state == "rejected":
        queue_state = "completed"
    elif blockers or state in {"blocked", "looping", "killed"}:
        queue_state = "blocked"
    elif state == "proof_ready":
        queue_state = "approval_waiting"
    else:
        queue_state = "runnable"
    return {
        "id": task.get("id"),
        "goal": task.get("goal"),
        "state": state,
        "queue_state": queue_state,
        "approval": approval,
        "worker_role": task.get("worker_role"),
        "dependencies": task.get("dependencies", []),
        "blocked_by": blockers,
        "updated_at": task.get("updated_at"),
    }


def build_queue_snapshot(root: Path) -> dict[str, Any]:
    policy = read_proof_policy(root)
    rows = [task_queue_row(root, task, policy) for task in list_tasks(root)]
    groups = {
        "runnable": [row for row in rows if row["queue_state"] == "runnable"],
        "blocked": [row for row in rows if row["queue_state"] == "blocked"],
        "approval_waiting": [row for row in rows if row["queue_state"] == "approval_waiting"],
        "completed": [row for row in rows if row["queue_state"] == "completed"],
    }
    snapshot = {
        "created_at": utc_now(),
        "policy": {"dependency_gate": policy.get("dependency_gate", "verified")},
        "counts": {name: len(group) for name, group in groups.items()},
        "groups": groups,
    }
    write_json(state_path(root, QUEUE_FILE), snapshot)
    return snapshot


def expected_adapter(root: Path, task: dict[str, Any]) -> dict[str, Any]:
    command = task.get("execution", {}).get("agent_command")
    adapters = read_json_optional(state_path(root, ADAPTERS_FILE), {"adapters": {}}).get("adapters", {})
    if command in {None, "", "dry-run"}:
        return {"name": "dry-run", "configured": True, "command": "dry-run"}
    for name, config in sorted(adapters.items()):
        if config.get("command") == command:
            return {"name": name, "configured": True, "command": command}
    return {"name": "shell", "configured": bool(read_proof_policy(root).get("allow_shell_adapter", True)), "command": command}


def task_context_status(root: Path, task_id: str) -> dict[str, Any]:
    path = task_artifact_path(root, CONTEXT_MANIFEST, task_id)
    return {
        "available": path.exists(),
        "path": str(path),
    }


def build_queue_plan(root: Path, snapshot: dict[str, Any], limit: int | None = None) -> dict[str, Any]:
    tasks_by_id = {task["id"]: task for task in list_tasks(root)}
    adapters_path = state_path(root, ADAPTERS_FILE)
    adapters = read_json_optional(adapters_path, {"adapters": {}}).get("adapters", {})
    policy = read_proof_policy(root)
    runnable = sorted(
        snapshot["groups"]["runnable"],
        key=lambda row: (
            WORKER_ROLE_ORDER.get(row.get("worker_role") or "builder", 99),
            row.get("updated_at") or "",
            row.get("id") or "",
        ),
    )
    if limit is not None:
        runnable = runnable[:limit]

    plan_items: list[dict[str, Any]] = []
    for index, row in enumerate(runnable, start=1):
        task = tasks_by_id[row["id"]]
        context_status = task_context_status(root, row["id"])
        adapter = expected_adapter(root, task)
        plan_items.append(
            {
                "position": index,
                "task_id": row["id"],
                "goal": row["goal"],
                "worker_role": row.get("worker_role"),
                "queue_state": row["queue_state"],
                "dependencies": row.get("dependencies", []),
                "dependency_status": {
                    "blocked": bool(row.get("blocked_by")),
                    "blocked_by": row.get("blocked_by", []),
                },
                "expected_adapter": adapter,
                "adapter_readiness": queue_plan_adapter_readiness(root, adapter, adapters, adapters_path, policy),
                "context": context_status,
                "proof_requirement": task.get("execution", {}).get("required_artifact", "proof_packet"),
                "will_execute": False,
            }
        )

    plan = {
        "created_at": utc_now(),
        "dry": True,
        "will_execute": False,
        "source_queue_path": str(state_path(root, QUEUE_FILE)),
        "items": plan_items,
        "excluded_counts": {
            "blocked": snapshot["counts"]["blocked"],
            "approval_waiting": snapshot["counts"]["approval_waiting"],
            "completed": snapshot["counts"]["completed"],
        },
    }
    write_json(state_path(root, QUEUE_PLAN_FILE), plan)
    return plan


def queue_plan_adapter_readiness(
    root: Path,
    adapter: dict[str, Any],
    adapters: dict[str, Any],
    adapters_path: Path,
    policy: dict[str, Any],
) -> dict[str, Any]:
    name = adapter.get("name")
    queue_dispatch_allowed = bool(policy.get("allow_queue_dispatch", False))
    if name == "dry-run":
        return {
            "adapter": name,
            "configured": True,
            "ready": True,
            "command_source": "built-in",
            "policy": {"allow_queue_dispatch": queue_dispatch_allowed},
            "bundle": model_bundle_readiness(root, name),
            "blocking_reasons": [],
        }
    if name == "shell":
        return {
            "adapter": name,
            "configured": bool(adapter.get("configured")),
            "ready": False,
            "command_source": "task.execution.agent_command",
            "policy": {"allow_queue_dispatch": queue_dispatch_allowed},
            "bundle": model_bundle_readiness(root, name),
            "blocking_reasons": ["queue dispatch requires a named configured adapter"],
        }
    return build_adapter_readiness(root, str(name), adapters, adapters_path)


def build_queue_dispatch_preflight(root: Path, plan: dict[str, Any], plan_path: Path) -> dict[str, Any]:
    if not plan["items"]:
        return {
            "created_at": plan["created_at"],
            "plan_path": str(plan_path),
            "source_queue_path": plan["source_queue_path"],
            "ready": False,
            "would_dispatch": False,
            "selected_task_id": None,
            "goal": None,
            "worker_role": None,
            "expected_adapter": None,
            "adapter_readiness": None,
            "context": None,
            "proof_requirement": None,
            "blocking_reasons": ["no planned runnable tasks"],
        }

    selected = plan["items"][0]
    readiness = selected["adapter_readiness"]
    blocking_reasons = list(readiness.get("blocking_reasons", []))
    if not selected["context"]["available"]:
        blocking_reasons.append("context manifest is missing")
    blocking_reasons += [r for r in dispatch_refusals(root, selected) if r not in blocking_reasons]

    return {
        "created_at": plan["created_at"],
        "plan_path": str(plan_path),
        "source_queue_path": plan["source_queue_path"],
        "ready": not blocking_reasons,
        "would_dispatch": not blocking_reasons,
        "selected_task_id": selected["task_id"],
        "goal": selected["goal"],
        "worker_role": selected.get("worker_role"),
        "expected_adapter": selected["expected_adapter"],
        "adapter_readiness": readiness,
        "context": selected["context"],
        "proof_requirement": selected["proof_requirement"],
        "blocking_reasons": blocking_reasons,
    }


def write_queue_dispatch_receipt(root: Path, receipt: dict[str, Any]) -> Path:
    receipt_dir = state_path(root, QUEUE_DISPATCHES_DIR, f"dispatch-{time.time_ns()}")
    receipt_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = receipt_dir / "receipt.json"
    write_json(receipt_path, receipt)
    return receipt_path


def queue_dispatch_notification_data(receipt: dict[str, Any]) -> dict[str, Any]:
    return {
        "receipt_path": receipt.get("receipt_path"),
        "adapter_name": receipt.get("adapter_name") or receipt.get("adapter_mode"),
        "return_code": receipt.get("return_code"),
        "final_return_code": receipt.get("final_return_code"),
        "proof_status": receipt.get("proof_policy_status"),
    }


def queue_dispatch_receipt_paths(root: Path) -> list[Path]:
    dispatches_dir = state_path(root, QUEUE_DISPATCHES_DIR)
    if not dispatches_dir.exists():
        return []
    return sorted(dispatches_dir.glob("*/receipt.json"), key=lambda path: path.parent.name, reverse=True)


def queue_dispatch_receipt_row(path: Path) -> dict[str, Any]:
    receipt = read_json(path)
    return {
        "dispatch_id": path.parent.name,
        "selected_task_id": receipt.get("selected_task_id"),
        "adapter": receipt.get("adapter_name") or receipt.get("adapter_mode"),
        "status": receipt.get("status"),
        "return_code": receipt.get("return_code"),
        "final_return_code": receipt.get("final_return_code"),
        "proof_status": receipt.get("proof_policy_status"),
        "created_at": receipt.get("created_at"),
        "finished_at": receipt.get("finished_at"),
        "receipt_path": str(path),
    }


def filter_queue_dispatch_rows(
    rows: list[dict[str, Any]],
    task_id: str | None = None,
    status: str | None = None,
    proof_status: str | None = None,
) -> list[dict[str, Any]]:
    filtered = rows
    if task_id:
        filtered = [row for row in filtered if row["selected_task_id"] == task_id]
    if status:
        filtered = [row for row in filtered if row["status"] == status]
    if proof_status:
        if proof_status == "none":
            filtered = [row for row in filtered if row["proof_status"] is None]
        else:
            filtered = [row for row in filtered if row["proof_status"] == proof_status]
    return filtered


def queue_dispatch_filter_summary(task_id: str | None, status: str | None, proof_status: str | None) -> str:
    parts = []
    if task_id:
        parts.append(f"task={task_id}")
    if status:
        parts.append(f"status={status}")
    if proof_status:
        parts.append(f"proof={proof_status}")
    return ", ".join(parts)


def print_queue_dispatch_rows(rows: list[dict[str, Any]], task_id: str | None, status: str | None, proof_status: str | None) -> None:
    filters = queue_dispatch_filter_summary(task_id, status, proof_status)
    if filters:
        print(f"filters: {filters}")
    if not rows:
        print("No queue dispatch receipts match filters." if filters else "No queue dispatch receipts.")
        return
    print(f"dispatches: {len(rows)}")
    for row in rows:
        print(
            f"{row['dispatch_id']} task={row['selected_task_id']} adapter={row['adapter']} "
            f"status={row['status']} final_rc={row['final_return_code']} proof={row['proof_status'] or '-'}"
        )


def build_queue_dispatch_prune_plan(root: Path, keep: int) -> dict[str, Any]:
    if keep < 0:
        raise SystemExit("--keep must be zero or greater.")
    receipt_paths = queue_dispatch_receipt_paths(root)
    kept_paths = receipt_paths[:keep]
    prunable_paths = receipt_paths[keep:]
    return {
        "created_at": utc_now(),
        "dry_run": True,
        "will_delete": False,
        "keep": keep,
        "total_count": len(receipt_paths),
        "kept_count": len(kept_paths),
        "prunable_count": len(prunable_paths),
        "kept_receipt_paths": [str(path) for path in kept_paths],
        "prunable_receipt_paths": [str(path) for path in prunable_paths],
    }


def print_queue_dispatch_prune_plan(plan: dict[str, Any]) -> None:
    print(f"dry_run: {str(plan['dry_run']).lower()}")
    print(f"will_delete: {str(plan['will_delete']).lower()}")
    print(f"keep: {plan['keep']}")
    print(f"total: {plan['total_count']}")
    print(f"kept: {plan['kept_count']}")
    for path in plan["kept_receipt_paths"]:
        print(f"  keep {path}")
    print(f"prunable: {plan['prunable_count']}")
    for path in plan["prunable_receipt_paths"]:
        print(f"  prune {path}")


def queue_dispatch_artifact_paths(receipt_path: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    paths = {
        "receipt_path": str(receipt_path),
        "artifact_path": receipt.get("artifact_path"),
        "proof_path": receipt.get("proof_path"),
        "stdout_path": receipt.get("stdout_path"),
        "stderr_path": receipt.get("stderr_path"),
    }
    artifact_keys = ("artifact_path", "proof_path", "stdout_path", "stderr_path")
    if not any(paths[key] for key in artifact_keys):
        raise SystemExit(f"No artifact paths recorded for dispatch receipt: {receipt_path}")
    return {
        "dispatch_id": receipt_path.parent.name,
        "selected_task_id": receipt.get("selected_task_id"),
        "adapter": receipt.get("adapter_name") or receipt.get("adapter_mode"),
        "paths": paths,
    }


def print_queue_dispatch_artifact_paths(payload: dict[str, Any]) -> None:
    print(f"dispatch: {payload['dispatch_id']}")
    print(f"task: {payload['selected_task_id']}")
    print(f"adapter: {payload['adapter']}")
    for key, value in payload["paths"].items():
        if value:
            print(f"{key}: {value}")


def verify_queue_dispatch_receipt_paths(receipt_path: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    paths = {
        "receipt_path": str(receipt_path),
        "artifact_path": receipt.get("artifact_path"),
        "proof_path": receipt.get("proof_path"),
        "stdout_path": receipt.get("stdout_path"),
        "stderr_path": receipt.get("stderr_path"),
    }
    checked = []
    missing = []
    for key, value in paths.items():
        if value is None:
            continue
        exists = Path(value).exists()
        checked.append({"key": key, "path": value, "exists": exists})
        if not exists:
            missing.append(key)
    return {
        "dispatch_id": receipt_path.parent.name,
        "selected_task_id": receipt.get("selected_task_id"),
        "adapter": receipt.get("adapter_name") or receipt.get("adapter_mode"),
        "status": "pass" if not missing else "fail",
        "missing_path_keys": missing,
        "checked_paths": checked,
    }


def print_queue_dispatch_integrity(payload: dict[str, Any]) -> None:
    print(f"dispatch: {payload['dispatch_id']}")
    print(f"integrity: {payload['status']}")
    print(f"checked_paths: {len(payload['checked_paths'])}")
    if payload["missing_path_keys"]:
        print(f"missing: {', '.join(payload['missing_path_keys'])}")


def queue_dispatch_export_files(root: Path, integrity: dict[str, Any]) -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for row in integrity["checked_paths"]:
        path = Path(row["path"])
        candidates = sorted(child for child in path.rglob("*") if child.is_file()) if path.is_dir() else [path]
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved not in seen:
                seen.add(resolved)
                files.append(candidate)
    return files


def export_queue_dispatch_receipt(root: Path, receipt_path: Path, receipt: dict[str, Any], raw: bool = False) -> dict[str, Any]:
    integrity = verify_queue_dispatch_receipt_paths(receipt_path, receipt)
    if integrity["status"] != "pass":
        raise SystemExit(f"Cannot export dispatch receipt. Missing: {', '.join(integrity['missing_path_keys'])}")
    files = queue_dispatch_export_files(root, integrity)
    export_dir = state_path(root, EXPORTS_DIR)
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = export_dir / f"queue-dispatch-{receipt_path.parent.name}-{stamp}{'-raw' if raw else ''}.tar.gz"
    manifest_path = f"{STATE_DIR}/{EXPORTS_DIR}/queue-dispatch-{receipt_path.parent.name}-manifest.json"
    manifest = {
        "created_at": utc_now(),
        "dispatch_id": receipt_path.parent.name,
        "integrity_status": integrity["status"],
        "missing_path_keys": integrity["missing_path_keys"],
    }
    entries = [(path, path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name) for path in files]
    manifest = redact.write_bundle(out, entries, root, manifest_path, manifest, raw)
    return {
        "dispatch_id": receipt_path.parent.name,
        "export_path": str(out),
        "export_sha256": file_sha256(out),
        "manifest_path": manifest_path,
        "included_count": manifest["included_count"],
        "included_files": manifest["included_files"],
        "omitted_files": manifest["omitted_files"],
        "redacted": manifest["redacted"],
        "integrity": integrity,
    }


def print_queue_dispatch_export(payload: dict[str, Any]) -> None:
    print(f"dispatch: {payload['dispatch_id']}")
    print(f"export: {payload['export_path']}")
    print(f"sha256: {payload['export_sha256']}")
    print(f"included_files: {payload['included_count']}")
    print_export_notice(payload)


def print_export_notice(notice: dict[str, Any]) -> None:
    if not notice["redacted"]:
        print(redact.RAW_WARNING, file=sys.stderr)
        return
    print("Redacted copy: secrets of known shapes, home paths, user and host names and e-mails are replaced. Read it before sharing; it cannot catch everything.")
    for row in notice["omitted_files"]:
        print(f"left out: {row['file']} ({row['reason']})")


def queue_dispatch_export_dispatch_id(path: Path) -> str | None:
    name = path.name
    if not name.startswith("queue-dispatch-") or not name.endswith(".tar.gz"):
        return None
    raw = name.removeprefix("queue-dispatch-").removesuffix(".tar.gz").removesuffix("-raw")
    if "-" not in raw:
        return None
    return raw.rsplit("-", 1)[0]


def queue_dispatch_export_rows(root: Path) -> list[dict[str, Any]]:
    export_dir = state_path(root, EXPORTS_DIR)
    if not export_dir.exists():
        return []
    rows = []
    for path in sorted(export_dir.glob("queue-dispatch-*.tar.gz"), key=lambda candidate: (candidate.stat().st_mtime, candidate.name), reverse=True):
        stat = path.stat()
        rows.append(
            {
                "filename": path.name,
                "export_path": str(path),
                "size_bytes": stat.st_size,
                "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "dispatch_id": queue_dispatch_export_dispatch_id(path),
            }
        )
    return rows


def resolve_queue_dispatch_export_path(root: Path, raw: str) -> Path:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = (root / candidate).resolve()
    if candidate.exists() and candidate.is_file():
        return candidate

    by_filename = state_path(root, EXPORTS_DIR, raw)
    if by_filename.exists() and by_filename.is_file():
        return by_filename
    raise SystemExit(f"Unknown queue dispatch export: {raw}")


def show_queue_dispatch_export(root: Path, raw: str) -> dict[str, Any]:
    export_path = resolve_queue_dispatch_export_path(root, raw)
    stat = export_path.stat()
    manifest_path = None
    manifest = None
    with tarfile.open(export_path, "r:gz") as tar:
        for member in tar.getmembers():
            if member.name.endswith("-manifest.json"):
                extracted = tar.extractfile(member)
                if extracted is not None:
                    manifest_path = member.name
                    manifest = json.loads(extracted.read().decode("utf-8"))
                    break
    dispatch_id = manifest.get("dispatch_id") if manifest else queue_dispatch_export_dispatch_id(export_path)
    included_count = manifest.get("included_count") if manifest else None
    return {
        "dispatch_id": dispatch_id,
        "export_path": str(export_path),
        "filename": export_path.name,
        "size_bytes": stat.st_size,
        "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
        "sha256": file_sha256(export_path),
        "manifest_path": manifest_path,
        "manifest": manifest,
        "included_count": included_count,
    }


def print_queue_dispatch_export_show(payload: dict[str, Any]) -> None:
    print(f"dispatch: {payload['dispatch_id'] or '-'}")
    print(f"export: {payload['export_path']}")
    print(f"size: {payload['size_bytes']}")
    print(f"sha256: {payload['sha256']}")
    print(f"manifest: {payload['manifest_path'] or '-'}")
    print(f"included_files: {payload['included_count'] if payload['included_count'] is not None else '-'}")


def write_queue_dispatch_export_delete_receipt(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    deletion_id = f"export-delete-{time.time_ns()}"
    receipt_path = state_path(root, EXPORT_DELETIONS_DIR, deletion_id, "receipt.json")
    receipt = {
        **payload,
        "deletion_id": deletion_id,
        "deleted_at": utc_now(),
        "confirmed": True,
        "receipt_path": str(receipt_path),
    }
    write_json(receipt_path, receipt)
    return receipt


def delete_queue_dispatch_export(root: Path, raw: str) -> dict[str, Any]:
    export_path = resolve_queue_dispatch_export_path(root, raw)
    export_root = state_path(root, EXPORTS_DIR).resolve()
    resolved = export_path.resolve()
    if not resolved.is_relative_to(export_root):
        raise SystemExit(f"Refusing to delete export outside {export_root}: {export_path}")
    if queue_dispatch_export_dispatch_id(export_path) is None:
        raise SystemExit(f"Refusing to delete non-TaskRail queue dispatch export: {export_path}")
    payload = {
        "deleted": True,
        "export_path": str(export_path),
        "filename": export_path.name,
        "dispatch_id": queue_dispatch_export_dispatch_id(export_path),
        "size_bytes": export_path.stat().st_size,
        "sha256": file_sha256(export_path),
        "receipt_cleanup": False,
    }
    export_path.unlink()
    receipt = write_queue_dispatch_export_delete_receipt(root, payload)
    append_event(
        root,
        "queue_dispatch_export_deleted",
        {
            "deletion_id": receipt["deletion_id"],
            "export_path": receipt["export_path"],
            "dispatch_id": receipt["dispatch_id"],
            "sha256": receipt["sha256"],
            "receipt_path": receipt["receipt_path"],
        },
    )
    return receipt


def print_queue_dispatch_export_delete(payload: dict[str, Any]) -> None:
    print(f"deleted: {str(payload['deleted']).lower()}")
    print(f"dispatch: {payload['dispatch_id'] or '-'}")
    print(f"export: {payload['export_path']}")
    print(f"sha256: {payload['sha256']}")
    print(f"receipt_cleanup: {str(payload['receipt_cleanup']).lower()}")
    print(f"delete_receipt: {payload['receipt_path']}")


def queue_dispatch_export_deletion_receipt_paths(root: Path) -> list[Path]:
    deletions_dir = state_path(root, EXPORT_DELETIONS_DIR)
    if not deletions_dir.exists():
        return []
    return sorted(deletions_dir.glob("*/receipt.json"), key=lambda path: path.parent.name, reverse=True)


def queue_dispatch_export_deletion_row(path: Path) -> dict[str, Any]:
    receipt = read_json(path)
    return {
        "deletion_id": receipt.get("deletion_id") or path.parent.name,
        "deleted_at": receipt.get("deleted_at"),
        "filename": receipt.get("filename"),
        "export_path": receipt.get("export_path"),
        "dispatch_id": receipt.get("dispatch_id"),
        "sha256": receipt.get("sha256"),
        "size_bytes": receipt.get("size_bytes"),
        "confirmed": receipt.get("confirmed"),
        "receipt_path": str(path),
    }


def queue_dispatch_export_deletion_rows(root: Path) -> list[dict[str, Any]]:
    return [queue_dispatch_export_deletion_row(path) for path in queue_dispatch_export_deletion_receipt_paths(root)]


def resolve_queue_dispatch_export_deletion_receipt_path(root: Path, raw: str) -> Path:
    deletion_root = state_path(root, EXPORT_DELETIONS_DIR).resolve()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = (root / candidate).resolve()
    if candidate.is_dir():
        candidate = candidate / "receipt.json"
    if candidate.exists() and candidate.is_file() and candidate.resolve().is_relative_to(deletion_root):
        return candidate

    raw_path = Path(raw)
    if not raw_path.is_absolute() and len(raw_path.parts) == 1:
        by_id = state_path(root, EXPORT_DELETIONS_DIR, raw, "receipt.json")
        if by_id.exists() and by_id.is_file():
            return by_id
    raise SystemExit(f"Unknown queue dispatch export deletion receipt: {raw}")


def show_queue_dispatch_export_deletion(root: Path, raw: str) -> dict[str, Any]:
    receipt_path = resolve_queue_dispatch_export_deletion_receipt_path(root, raw)
    receipt = read_json(receipt_path)
    row = queue_dispatch_export_deletion_row(receipt_path)
    return {**row, "receipt": receipt}


def queue_dispatch_export_deletion_path_payload(root: Path, raw: str) -> dict[str, Any]:
    receipt_path = resolve_queue_dispatch_export_deletion_receipt_path(root, raw)
    receipt = read_json(receipt_path)
    return {
        "deletion_id": receipt.get("deletion_id") or receipt_path.parent.name,
        "receipt_path": str(receipt_path),
    }


def print_queue_dispatch_export_deletion_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("No queue dispatch export deletion receipts.")
        return
    print(f"deletions: {len(rows)}")
    for row in rows:
        print(
            f"{row['deletion_id']} dispatch={row['dispatch_id'] or '-'} "
            f"filename={row['filename'] or '-'} deleted_at={row['deleted_at'] or '-'} "
            f"receipt={row['receipt_path']}"
        )


def print_queue_dispatch_export_deletion_show(payload: dict[str, Any]) -> None:
    print(f"deletion: {payload['deletion_id']}")
    print(f"deleted_at: {payload['deleted_at'] or '-'}")
    print(f"dispatch: {payload['dispatch_id'] or '-'}")
    print(f"filename: {payload['filename'] or '-'}")
    print(f"export: {payload['export_path'] or '-'}")
    print(f"sha256: {payload['sha256'] or '-'}")
    print(f"size: {payload['size_bytes'] if payload['size_bytes'] is not None else '-'}")
    print(f"confirmed: {str(bool(payload['confirmed'])).lower()}")
    print(f"receipt: {payload['receipt_path']}")


def build_queue_dispatch_export_prune_plan(root: Path, keep: int) -> dict[str, Any]:
    if keep < 0:
        raise SystemExit("--keep must be zero or greater.")
    rows = queue_dispatch_export_rows(root)
    kept_rows = rows[:keep]
    prunable_rows = rows[keep:]
    return {
        "created_at": utc_now(),
        "dry_run": True,
        "will_delete": False,
        "keep": keep,
        "total_count": len(rows),
        "kept_count": len(kept_rows),
        "prunable_count": len(prunable_rows),
        "kept_export_paths": [row["export_path"] for row in kept_rows],
        "prunable_export_paths": [row["export_path"] for row in prunable_rows],
        "kept_exports": kept_rows,
        "prunable_exports": prunable_rows,
    }


def print_queue_dispatch_export_prune_plan(plan: dict[str, Any]) -> None:
    print(f"dry_run: {str(plan['dry_run']).lower()}")
    print(f"will_delete: {str(plan['will_delete']).lower()}")
    print(f"keep: {plan['keep']}")
    print(f"total: {plan['total_count']}")
    print(f"kept: {plan['kept_count']}")
    for path in plan["kept_export_paths"]:
        print(f"  keep {path}")
    print(f"prunable: {plan['prunable_count']}")
    for path in plan["prunable_export_paths"]:
        print(f"  prune {path}")


def print_queue_dispatch_export_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("No queue dispatch export bundles.")
        return
    print(f"exports: {len(rows)}")
    for row in rows:
        print(f"{row['filename']} dispatch={row['dispatch_id'] or '-'} size={row['size_bytes']} path={row['export_path']}")


def resolve_queue_dispatch_receipt_path(root: Path, raw: str) -> Path:
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = (root / candidate).resolve()
    if candidate.is_dir():
        candidate = candidate / "receipt.json"
    if candidate.exists():
        return candidate

    by_id = state_path(root, QUEUE_DISPATCHES_DIR, raw, "receipt.json")
    if by_id.exists():
        return by_id
    raise SystemExit(f"Unknown queue dispatch receipt: {raw}")


def dispatch_queue_dry_run(root: Path, plan: dict[str, Any], quiet: bool = False, run_proof: bool = False) -> dict[str, Any]:
    if not plan["items"]:
        raise SystemExit("No planned runnable tasks to dispatch.")
    selected = plan["items"][0]
    task_id = selected["task_id"]
    task = read_json(task_file_path(root, task_id))

    started_at = utc_now()
    return_code: int
    error: str | None = None
    try:
        task, context = prepare_dispatch(root, task, activate=True)
        if quiet:
            with contextlib.redirect_stdout(io.StringIO()):
                return_code = run_dry(root, task, context)
        else:
            return_code = run_dry(root, task, context)
    except SystemExit as exc:
        return_code = int(exc.code) if isinstance(exc.code, int) else 2
        error = str(exc)
        print(error, file=sys.stderr)

    receipt = {
        "created_at": utc_now(),
        "started_at": started_at,
        "finished_at": utc_now(),
        "status": "completed" if return_code == 0 else "failed",
        "selected_task_id": task_id,
        "goal": selected["goal"],
        "worker_role": selected.get("worker_role"),
        "adapter_mode": "dry-run",
        "adapter_name": None,
        "expected_adapter": selected.get("expected_adapter"),
        "command_source": None,
        "return_code": return_code,
        "error": error,
        "artifact_path": None,
        "run_meta_path": None,
        "stdout_path": None,
        "stderr_path": None,
        "proof_requested": run_proof,
        "proof_ran": False,
        "proof_return_code": None,
        "proof_path": None,
        "proof_policy_status": None,
        "proof_failing_check_count": None,
        "approval_status": task.get("approval", {}).get("status"),
        "proof_next_hint": "Run: taskrail proof --check-acceptance --strict",
        "plan_path": str(state_path(root, QUEUE_PLAN_FILE)),
        "will_execute_external_adapter": False,
        "final_return_code": return_code,
    }
    receipt_path = write_queue_dispatch_receipt(root, receipt)
    receipt["receipt_path"] = str(receipt_path)
    write_json(receipt_path, receipt)
    append_notification(root, "queue_dispatch_started", task_id, queue_dispatch_notification_data(receipt))
    if return_code == 0 and run_proof:
        proof_return_code = run_dispatch_proof(root, receipt, receipt_path, quiet)
        receipt["final_return_code"] = proof_return_code
        if proof_return_code != 0:
            receipt["status"] = "failed"
        write_json(receipt_path, receipt)
        if proof_return_code != 0:
            append_notification(root, "queue_dispatch_proof_failed", task_id, queue_dispatch_notification_data(receipt))
    append_event(root, "queue_dispatch_completed", {"task_id": task_id, "return_code": return_code, "receipt_path": str(receipt_path)})
    append_notification(root, "queue_dispatch_completed", task_id, queue_dispatch_notification_data(receipt))
    return receipt


def proof_failure_count(proof: dict[str, Any]) -> int:
    checks = proof.get("checks", []) + proof.get("acceptance_checks", [])
    failed = [check for check in checks if check.get("status") == "fail"]
    if proof.get("policy", {}).get("status") == "fail":
        failed.append({"name": "proof_policy"})
    return len(failed)


class RunReplaced(SystemExit):
    """The task was run again between the run a proof is wanted for and that proof."""


def run_dispatch_proof(root: Path, receipt: dict[str, Any], receipt_path: Path, quiet: bool) -> int:
    proof_return_code, why = 0, ""
    try:
        proof_args = argparse.Namespace(check_acceptance=True, strict=True, summary=None, task_id=receipt["selected_task_id"],
                                        run_id=Path(receipt["run_meta_path"]).parent.name if receipt.get("run_meta_path") else None)
        if quiet:
            with contextlib.redirect_stdout(io.StringIO()):
                command_proof(proof_args)
        else:
            command_proof(proof_args)
    except RunReplaced as exc:  # the packet on disk, if any, is about another run
        print(exc, file=sys.stderr)
        receipt.update(proof_ran=False, proof_return_code=2, error=str(exc))
        write_json(receipt_path, receipt)
        return 2
    except SystemExit as exc:
        proof_return_code, why = int(exc.code) if isinstance(exc.code, int) else 2, str(exc)

    proof_path = task_artifact_path(root, PROOF_PACKET, receipt["selected_task_id"])
    proof = getattr(proof_args, "packet", None)  # what this proof wrote, never a packet that was there before
    if proof is None:
        receipt.update(proof_ran=False, proof_return_code=proof_return_code or 2, error=f"no proof was made: {why}")
        write_json(receipt_path, receipt)
        return proof_return_code or 2
    receipt.update(
        {
            "proof_ran": True,
            "proof_return_code": proof_return_code,
            "proof_path": str(proof_path),
            "proof_policy_status": proof.get("policy", {}).get("status"),
            "proof_failing_check_count": proof_failure_count(proof),
            "approval_status": proof.get("approval", {}).get("status"),
        }
    )
    write_json(receipt_path, receipt)
    return proof_return_code


def dispatch_queue_adapter(root: Path, plan: dict[str, Any], quiet: bool = False, run_proof: bool = False) -> dict[str, Any]:
    if not plan["items"]:
        raise SystemExit("No planned runnable tasks to dispatch.")
    selected = plan["items"][0]
    with writers.task_lock(state_path(root), selected["task_id"]):  # one step from the start to the proof: the receipt is about this run
        return _dispatch_queue_adapter(root, selected, quiet, run_proof)


def _dispatch_queue_adapter(root: Path, selected: dict[str, Any], quiet: bool, run_proof: bool) -> dict[str, Any]:
    task_id = selected["task_id"]
    task = read_json(task_file_path(root, task_id))

    adapter = selected.get("expected_adapter", {})
    adapter_name = adapter.get("name")
    command = adapter.get("command")
    if adapter_name in {None, "", "dry-run", "shell"} or not adapter.get("configured"):
        raise SystemExit(
            "Queue dispatch requires an explicit configured adapter for the selected task. "
            "Run: taskrail adapters add <name> --command '...'"
        )
    if not command or command == "dry-run":
        raise SystemExit("Queue dispatch selected adapter has no executable command.")

    refuse_shared_files(root, task, adapter)  # before the task becomes the active one; decided for good when the worker starts
    task, context = prepare_dispatch(root, task, activate=True)
    authorization.require_command(root, task, command)
    require_model_bundle_if_needed(root, adapter_name)

    started_at = utc_now()
    receipt = {
        "created_at": started_at,
        "started_at": started_at,
        "finished_at": None,
        "status": "started",
        "selected_task_id": task_id,
        "goal": selected["goal"],
        "worker_role": selected.get("worker_role"),
        "adapter_mode": "configured-adapter",
        "adapter_name": adapter_name,
        "expected_adapter": adapter,
        "command_source": str(state_path(root, ADAPTERS_FILE)),
        "return_code": None,
        "error": None,
        "artifact_path": None,
        "run_meta_path": None,
        "stdout_path": None,
        "stderr_path": None,
        "proof_requested": run_proof,
        "proof_ran": False,
        "proof_return_code": None,
        "proof_path": None,
        "proof_policy_status": None,
        "proof_failing_check_count": None,
        "approval_status": task.get("approval", {}).get("status"),
        "proof_next_hint": "Run: taskrail proof --check-acceptance --strict",
        "plan_path": str(state_path(root, QUEUE_PLAN_FILE)),
        "will_execute_external_adapter": True,
        "final_return_code": None,
    }
    receipt_path = write_queue_dispatch_receipt(root, receipt)
    receipt["receipt_path"] = str(receipt_path)
    write_json(receipt_path, receipt)
    append_event(root, "queue_dispatch_started", {"task_id": task_id, "adapter": adapter_name, "receipt_path": str(receipt_path)})
    append_notification(root, "queue_dispatch_started", task_id, queue_dispatch_notification_data(receipt))

    earlier = (task.get("execution", {}).get("last_run") or {}).get("id")
    return_code: int
    error: str | None = None
    try:
        if quiet:
            with contextlib.redirect_stdout(io.StringIO()):
                return_code = run_adapter(root, task, context, adapter=adapter_name, command=command)
        else:
            return_code = run_adapter(root, task, context, adapter=adapter_name, command=command)
    except SystemExit as exc:
        return_code = int(exc.code) if isinstance(exc.code, int) else 2
        error = str(exc)

    updated_task = read_json(task_file_path(root, task_id))
    last_run = updated_task.get("execution", {}).get("last_run") or {}
    if last_run.get("id") == earlier:  # refused or deferred: no worker ran, and the earlier run is not this dispatch's
        last_run = {}
    meta_path = last_run.get("meta_path")
    artifact_path = str(Path(meta_path).parent) if meta_path else None
    receipt.update(
        {
            "finished_at": utc_now(),
            "status": "completed" if return_code == 0 else "failed",
            "return_code": return_code,
            "error": error,
            "artifact_path": artifact_path,
            "run_meta_path": meta_path,
            "tokens": last_run.get("tokens"),
            "usage_status": last_run.get("usage_status"),
            "stdout_path": last_run.get("stdout_path"),
            "stderr_path": last_run.get("stderr_path"),
            "approval_status": updated_task.get("approval", {}).get("status"),
            "final_return_code": return_code,
        }
    )
    if return_code == 0 and run_proof:
        proof_return_code = run_dispatch_proof(root, receipt, receipt_path, quiet)
        receipt["final_return_code"] = proof_return_code
        if proof_return_code != 0:
            receipt["status"] = "failed"
            append_notification(root, "queue_dispatch_proof_failed", task_id, queue_dispatch_notification_data(receipt))
    write_json(receipt_path, receipt)
    append_event(
        root,
        "queue_dispatch_completed",
        {"task_id": task_id, "adapter": adapter_name, "return_code": return_code, "receipt_path": str(receipt_path)},
    )
    append_notification(root, "queue_dispatch_completed", task_id, queue_dispatch_notification_data(receipt))
    return receipt


def command_init(args: argparse.Namespace) -> int:
    """Creates what is missing and never changes what exists: an agent may call this, and the project's policy is its owner's."""
    root = current_root()
    taskrail_dir = state_path(root)
    existed = taskrail_dir.exists()
    taskrail_dir.mkdir(exist_ok=True)
    state_path(root, TASKS_DIR).mkdir(exist_ok=True)
    state = {
        "created_at": utc_now(),
        "name": args.name or root.name,
        "version": 1,
        "policy": {
            "human_approval_before_shared_state": True,
            "no_external_api_calls_in_dry_run": True,
            "default_max_minutes": 45,
            "default_max_no_progress_checkpoints": 2,
        },
    }
    created = []
    for name, data in (("state.json", state), (POLICY_FILE, {"proof": DEFAULT_PROOF_POLICY})):
        with contextlib.suppress(FileExistsError), open(state_path(root, name), "x", encoding="utf-8") as f:  # "x": never over a file made meanwhile
            f.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
            created.append(name)
    if created:
        append_event(root, "initialized", {"name": state["name"]})
    if existed:
        print(f"TaskRail is already initialized at {taskrail_dir}. "
              + (f"Created what was missing: {', '.join(created)}; nothing else was changed." if created else "Nothing was changed."))
    else:
        print(f"Initialized TaskRail state at {taskrail_dir}")
    return 0


def ensure_initialized(root: Path) -> None:
    if not state_path(root).exists():
        raise SystemExit("TaskRail is not initialized here. Run: taskrail init")


def command_new(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    acceptance_checks = [parse_acceptance_check(check) for check in (args.check or [])]
    base_check_count = len(acceptance_checks)
    acceptance_checks.extend(
        {
            "name": f"check_{base_check_count + index + 1}",
            "type": "command",
            "command": command,
        }
        for index, command in enumerate(args.check_command or [])
    )
    task = build_task_spec(
        goal=args.goal,
        reason=args.reason or "Loose human ask converted into a bounded task run.",
        allowed_paths=args.allow or ["."],
        excluded_paths=args.exclude or sorted(DEFAULT_EXCLUDED_DIRS),
        constraints=args.constraint,
        acceptance_checks=acceptance_checks,
        dependencies=args.depends_on or [],
        worker_role=args.role or "builder",
        stop_conditions=args.stop,
        agent_command=args.agent_command or "dry-run",
        model_route=args.model_route or "mock-worker",
        max_tokens=args.max_tokens,
        max_minutes=args.max_minutes,
        max_no_progress_checkpoints=args.max_no_progress_checkpoints,
    )
    for raw in (args.optional_check or []):
        chk = parse_acceptance_check(raw)
        chk["mandatory"] = False
        task["acceptance_checks"].append(chk)
    task["deliverables"] = list(args.deliverable or [])
    if getattr(args, "stop_condition", None):
        conds = []
        for raw in args.stop_condition:
            if raw.lstrip().startswith("{"):
                d = json.loads(raw)
            else:
                parts = raw.split(":", 3)  # kind:id:description[:check]
                if len(parts) < 3:
                    raise SystemExit("--stop-condition expects KIND:ID:DESCRIPTION[:CHECK] or a JSON object")
                d = {"kind": parts[0], "id": parts[1], "description": parts[2], **({"check": parts[3]} if len(parts) > 3 else {})}
            if isinstance(d.get("check"), str):
                d["check"] = parse_acceptance_check(d["check"])
            conds.append(d)
        bad = verify.stop_problems(conds)
        if bad:
            raise SystemExit("stop conditions: " + "; ".join(bad))
        task["stop_conditions"] = conds
    if args.verification_plan:
        plan = json.loads(Path(args.verification_plan).read_text(encoding="utf-8"))
        bad = verify.plan_problems(plan)
        if bad:
            raise SystemExit("verification plan: " + "; ".join(bad))
        task["verification_plan"] = plan  # the orchestrator's own answers from its planning turn; no extra model call
    task["verification_config"] = {"level": args.level, "consequential": bool(args.consequential), "human_required_for": []}
    if getattr(args, "max_usd", None) is not None:
        task["execution"]["budget"]["max_usd"] = positive_usd(args.max_usd)
    if getattr(args, "isolation", None) or (isolation.load(root) or {}).get("always"):
        task["acceptance_checks"].insert(0, isolation.spec(root))  # before the checks that run files, which may leave some behind
        if not task["deliverables"]:
            raise SystemExit("A task that needs isolation must name its files with --deliverable: nothing else leaves the sandbox. Nothing was created.")
    if boundary.context():  # created by a launched process (an MCP client, a worker): the success definition was not written by its owner
        task["checks_authored_in"] = boundary.context()
    write_task(root, task)
    verify.freeze_contract(state_path(root), task, reason="created")  # the success definition is frozen before any dispatch
    sync_active_artifact_mirrors(root, task["id"])
    append_event(root, "task_created", {"task_id": task["id"], "goal": args.goal})
    print(f"Wrote {task_file_path(root, task['id'])}")
    if any(c.get("type") == "isolation" for c in task["acceptance_checks"]):
        print("Isolation: the worker runs only in the OpenShell sandbox. The check commands run on this machine: a check that executes files of the worker gives them your rights.")
    print(f"Active task: {task['id']}")
    return 0


def build_task_spec(
    *,
    goal: str,
    reason: str,
    allowed_paths: list[str],
    excluded_paths: list[str],
    constraints: list[str] | None,
    acceptance_checks: list[dict[str, Any]],
    dependencies: list[str],
    worker_role: str,
    stop_conditions: list[str] | None,
    agent_command: str,
    model_route: str,
    max_tokens: int,
    max_minutes: float,
    max_no_progress_checkpoints: int,
) -> dict[str, Any]:
    now = utc_now()
    return {
        "id": f"task-{time.time_ns()}",
        "created_at": now,
        "updated_at": now,
        "goal": goal,
        "reason": reason,
        "scope": {
            "allowed_paths": allowed_paths,
            "excluded_paths": excluded_paths,
        },
        "constraints": constraints or [
            "Do not publish, submit, merge, or change shared state without human approval.",
            "Do not make external API calls during dry-run execution.",
        ],
        "acceptance_checks": acceptance_checks,
        "dependencies": dependencies,
        "worker_role": worker_role,
        "stop_conditions": stop_conditions or [
            "budget exhausted",
            "max minutes reached",
            "max no-progress checkpoints reached",
            "blocked on external credential, permission, or human decision",
        ],
        "approval": {
            "required_before_shared_state": True,
            "status": "pending",
        },
        "execution": {
            "state": "draft",
            "agent_command": agent_command,
            "model_route": model_route,
            "budget": {
                "max_tokens": max_tokens,
                "max_minutes": max_minutes,
                "max_no_progress_checkpoints": max_no_progress_checkpoints,
            },
            "no_progress_checkpoints": 0,
            "required_artifact": "proof_packet",
        },
    }


def positive_usd(value: float) -> float:
    try:
        return money.amount(value)
    except ValueError:
        raise SystemExit("--max-usd must be a number of dollars greater than 0") from None


def command_budget(args: argparse.Namespace) -> int:
    """Show a task's limits, or change them: a person's decision, recorded as a new version of the contract."""
    root = current_root()
    ensure_initialized(root)
    task_id = args.task_id or active_task_id(root)
    if args.max_tokens is not None or args.max_usd is not None:
        boundary.require_authority("taskrail budget")
        recover_interrupted(root, read_json(task_file_path(root, task_id)))
        with writers.task_lock(state_path(root), task_id):
            task = read_json(task_file_path(root, task_id))
            if task.get("execution", {}).get("state") == "running":
                raise SystemExit(f"task {task_id} is running; its limits cannot be changed now")
            require_intact_contract(root, task)  # an edited task is not accepted along with the new limit
            budget = task["execution"]["budget"]
            if args.max_tokens is not None:
                if args.max_tokens <= 0:
                    raise SystemExit("--max-tokens must be greater than 0")
                budget["max_tokens"] = args.max_tokens
            if args.max_usd is not None:
                budget["max_usd"] = positive_usd(args.max_usd)
            if task["execution"].get("last_checkpoint"):
                task["execution"]["last_checkpoint"]["limits_changed"] = True  # what it says about the old limit is history (verdict.of)
            task["updated_at"] = utc_now()
            save_task(root, task)
            contract = verify.freeze_contract(state_path(root), task, reason=args.reason or "limits changed by the user", reseal=True)
            append_event(root, "budget_changed", {"task_id": task_id, "budget": budget, "contract_version": contract["version"]})
    task = read_json(task_file_path(root, task_id))
    count_late_usage(root, task)
    print(f"task: {task_id}")
    print_use(task)
    return 0


def print_overrun(task: dict[str, Any]) -> None:
    """Next to every verdict: passing the checks does not hide that a limit was passed, and passing a limit does not make correct work wrong."""
    text = money.overrun_text(task.get("execution", {}))
    if text:
        print(f"{text}. This says nothing about the result: the verification above judges only the checks.")


def print_use(task: dict[str, Any], prefix: str = "") -> None:
    ex = task["execution"]
    print(f"{prefix}tokens: {usagefile.line(ex, (ex.get('budget') or {}).get('max_tokens'))}")
    if money.cap(ex) is not None or money.summary(ex)["usd"] is not None:
        print(f"{prefix}cost: {money.line(ex)}")


def over_budget(ex: dict[str, Any], return_code: int | None, output: str) -> tuple[str | None, str | None]:
    """(what ended the run: "budget", "no_price", "over" (it had finished its turn, over the limit) or None; which limit is used up or was in the way, in words, or None). Only the worker's own
    message with exit code 3 says that a limit stopped it: a used-up limit can go together with any other end."""
    said = [x for x in output.splitlines() if re.match(r"STOPPED: (task (dollar|token) budget|.*cannot price this worker)", x)][-1:] if return_code == 3 else []
    if said and "cannot price this worker" in said[0]:
        return "no_price", said[0][len("STOPPED: "):]
    ended = None if not said else "over" if "already ended" in said[0] else "budget"
    tokens = (ex.get("budget") or {}).get("max_tokens")
    refused = next((x[len("STOPPED: "):] for x in said if "next call" in x or "nothing was started" in x), None)
    why = f". Refused before it started: {refused}" if refused else ""
    if refused and "nothing was started" in refused and re.search(r"and \$?[^ ]*[1-9][^ ]* reserved", refused):
        return ended, f"shared limit: another worker of the same run had reserved what was left{why}"
    if any("dollar budget" in x for x in said) or not said and money.left(ex) == 0:
        return ended, f"dollar limit: {money.line(ex)}{why}" + (" (noticed after the worker's turn had ended)" if any("already ended" in x for x in said) else "")
    if said or tokens is not None and int(ex.get("tokens_used", 0) or 0) >= int(tokens):
        return ended, f"token limit: {usagefile.line(ex, tokens)}{why}"
    return None, None


def command_tasks(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    if args.tasks_command == "list":
        tasks = list_tasks(root)
        policy = read_proof_policy(root)
        active = None
        try:
            active = active_task_id(root)
        except SystemExit:
            active = None
        seen: dict[str, Any] = {}
        rows = [
            {
                "id": task.get("id"),
                "goal": task.get("goal"),
                "state": task.get("execution", {}).get("state"),
                **dict(zip(("verdict", "next_step"), verdict.of(state_path(root), root, task, policy, task.get("id") == active, seen))),
                "worker_role": task.get("worker_role"),
                "dependencies": task.get("dependencies", []),
                "blocked_by": task_dependency_blockers(root, task, policy),
                "active": task.get("id") == active,
                "updated_at": task.get("updated_at"),
            }
            for task in tasks
        ]
        if args.json:
            print(json.dumps({"active_task_id": active, "tasks": rows}, indent=2, sort_keys=True))
        else:
            for row in rows:
                marker = "*" if row["active"] else " "
                blocked = f" blocked_by={len(row['blocked_by'])}" if row["blocked_by"] else ""
                role = row["worker_role"] or "-"
                print(f"{marker} {row['id']} [{row['verdict']}] ({role}){blocked} {row['goal']}")
                print(f"    next: {row['next_step']}")
        return 0

    if args.tasks_command == "show":
        task_id = args.task_id or active_task_id(root)
        path = task_file_path(root, task_id)
        if not path.exists():
            raise SystemExit(f"Unknown task id: {task_id}")
        task = read_json(path)
        payload = {
            "id": task.get("id"),
            "goal": task.get("goal"),
            "reason": task.get("reason"),
            "scope": task.get("scope", {}),
            "constraints": task.get("constraints", []),
            "acceptance_checks": task.get("acceptance_checks", []),
            "dependencies": task.get("dependencies", []),
            "worker_role": task.get("worker_role"),
            "model_route": task.get("execution", {}).get("model_route"),
            "adapter_command": task.get("execution", {}).get("agent_command"),
            "budget": task.get("execution", {}).get("budget", {}),
            "stop_conditions": task.get("stop_conditions", []),
            "state": task.get("execution", {}).get("state"),
            "approval": task.get("approval", {}).get("status"),
            "updated_at": task.get("updated_at"),
            "path": str(path),
        }
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(f"task: {payload['id']}")
            print(f"goal: {payload['goal']}")
            print(f"reason: {payload['reason']}")
            print(f"state: {payload['state']}")
            print(f"approval: {payload['approval'] or '-'}")
            print(f"worker_role: {payload['worker_role'] or '-'}")
            print(f"model_route: {payload['model_route'] or '-'}")
            print(f"adapter_command: {payload['adapter_command'] or '-'}")
            budget = payload["budget"]
            print(
                "budget: "
                f"tokens={budget.get('max_tokens', '-')} "
                f"minutes={budget.get('max_minutes', '-')} "
                f"no_progress={budget.get('max_no_progress_checkpoints', '-')}"
            )
            print(f"dependencies: {', '.join(payload['dependencies']) if payload['dependencies'] else '-'}")
            print(f"scope_allowed: {', '.join(payload['scope'].get('allowed_paths', [])) or '-'}")
            print(f"scope_excluded: {', '.join(payload['scope'].get('excluded_paths', [])) or '-'}")
            print("constraints:")
            for item in payload["constraints"]:
                print(f"- {item}")
            print("acceptance_checks:")
            if payload["acceptance_checks"]:
                for check in payload["acceptance_checks"]:
                    print(f"- {check.get('name')}: {check.get('type', 'manual')}")
            else:
                print("- none")
            print("stop_conditions:")
            for item in payload["stop_conditions"]:
                print(f"- {item}")
            print(f"path: {payload['path']}")
        return 0

    if args.tasks_command == "use":
        path = task_file_path(root, args.task_id)
        if not path.exists():
            raise SystemExit(f"Unknown task id: {args.task_id}")
        select_task(root, args.task_id)
        append_event(root, "active_task_changed", {"task_id": args.task_id})
        print(f"Active task: {args.task_id}")
        return 0

    raise SystemExit("Unknown tasks command")


def command_github(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    if args.github_command != "issue":
        raise SystemExit("Unknown github command")
    if args.issue_command == "import":
        payload = read_issue_fixture(root, args.source)
        acceptance_checks = issue_acceptance_checks(payload["body"])
        task = build_task_spec(
            goal=payload["title"],
            reason=issue_reason(payload),
            allowed_paths=["."],
            excluded_paths=sorted(DEFAULT_EXCLUDED_DIRS),
            constraints=None,
            acceptance_checks=acceptance_checks,
            dependencies=[],
            worker_role="builder",
            stop_conditions=None,
            agent_command="dry-run",
            model_route="mock-worker",
            max_tokens=250_000,
            max_minutes=45,
            max_no_progress_checkpoints=2,
        )
        task["source"] = {
            "type": "github_issue_fixture",
            "path": payload["source_path"],
            "url": payload.get("url"),
            "number": payload.get("number"),
        }
        write_task(root, task)
        sync_active_artifact_mirrors(root, task["id"])
        append_event(root, "github_issue_imported", {"task_id": task["id"], "source": payload["source_path"]})
        result = {
            "task_id": task["id"],
            "goal": task["goal"],
            "source": task["source"],
            "acceptance_checks": len(task["acceptance_checks"]),
            "task_path": str(task_file_path(root, task["id"])),
        }
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            print(f"Imported GitHub issue fixture into task {task['id']}.")
            print(f"goal: {task['goal']}")
        return 0
    if args.issue_command == "export":
        task_id = args.task_id or active_task_id(root)
        task_path = task_file_path(root, task_id)
        if not task_path.exists():
            raise SystemExit(f"Unknown task id: {task_id}")
        task = read_json(task_path)
        proof_path = task_artifact_path(root, PROOF_PACKET, task_id)
        if not proof_path.exists():
            raise SystemExit(f"Cannot export GitHub issue comment. Missing proof packet: {proof_path}")
        proof = read_json(proof_path)
        context = read_json_optional(task_artifact_path(root, CONTEXT_MANIFEST, task_id))
        review = build_review_payload(root, proof, task)
        markdown = build_github_issue_export_markdown(task, context, proof, review)
        if args.raw:
            print(redact.RAW_WARNING, file=sys.stderr)
        else:
            markdown = redact.redact_text(markdown, root) + "\n<sub>" + redact.NOTICE.replace("<", "&lt;") + "</sub>\n"
        export_dir = state_path(root, EXPORTS_DIR)
        export_dir.mkdir(parents=True, exist_ok=True)
        out = export_dir / f"github-issue-comment-{task_id}{'-raw' if args.raw else ''}.md"
        out.write_text(markdown, encoding="utf-8")
        append_event(root, "github_issue_exported", {"task_id": task_id, "path": str(out)})
        result = {"task_id": task_id, "path": str(out), "bytes": len(markdown.encode("utf-8"))}
        if args.json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            print(f"Wrote {out}")
        return 0
    raise SystemExit("Unknown github issue command")


def read_issue_fixture(root: Path, source: str) -> dict[str, Any]:
    if source.startswith(("http://", "https://")):
        raise SystemExit("Network GitHub import is out of scope. Save the issue as a local JSON or Markdown fixture.")
    path = Path(source)
    if not path.is_absolute():
        path = root / path
    if not path.exists() or not path.is_file():
        raise SystemExit(f"Missing issue fixture: {path}")
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        title = str(data.get("title") or data.get("name") or "").strip()
        body = str(data.get("body") or data.get("description") or "").strip()
        if not title:
            raise SystemExit(f"Issue fixture is missing title: {path}")
        return {
            "title": title,
            "body": body,
            "url": data.get("html_url") or data.get("url"),
            "number": data.get("number"),
            "source_path": str(path),
        }
    title, body = parse_issue_markdown(text, path)
    return {"title": title, "body": body, "url": None, "number": None, "source_path": str(path)}


def parse_issue_markdown(text: str, path: Path) -> tuple[str, str]:
    lines = text.splitlines()
    title = ""
    body_start = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip()
            body_start = index + 1
        else:
            title = stripped
            body_start = index + 1
        break
    if not title:
        raise SystemExit(f"Issue fixture is missing title: {path}")
    body = "\n".join(lines[body_start:]).strip()
    return title, body


def issue_acceptance_checks(body: str) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for line in body.splitlines():
        stripped = line.strip()
        lowered = stripped.lower()
        if lowered.startswith(("- [ ]", "- [x]", "* [ ]", "* [x]")):
            label = stripped[5:].strip()
            if label:
                checks.append({"name": label, "type": "manual", "description": label})
    return checks


def issue_reason(payload: dict[str, Any]) -> str:
    parts = ["Imported from a local GitHub issue fixture."]
    if payload.get("number") is not None:
        parts.append(f"Issue number: {payload['number']}.")
    if payload.get("url"):
        parts.append(f"Issue URL: {payload['url']}.")
    body = payload.get("body") or ""
    if body:
        parts.append("Issue body:\n" + body[:4000])
    return "\n\n".join(parts)


def build_github_issue_export_markdown(
    task: dict[str, Any],
    context: dict[str, Any],
    proof: dict[str, Any],
    review: dict[str, Any],
) -> str:
    summary = review.get("proof_summary", {})
    acceptance = summary.get("acceptance", {})
    media = summary.get("media", {})
    diff = summary.get("diff", {})
    lines = [
        "## TaskRail Proof Summary",
        "",
        f"- Task: `{task.get('id')}`",
        f"- Goal: {task.get('goal')}",
        f"- State: `{task.get('execution', {}).get('state')}`",
        f"- Approval: `{task.get('approval', {}).get('status') or proof.get('approval', {}).get('status')}`",
        f"- Proof policy: `{review.get('policy', {}).get('status')}`",
        f"- Context files: `{context.get('included_count', '-')}`",
        f"- Checks: `{review.get('checks', {}).get('total', 0)} total, {review.get('checks', {}).get('failed', 0)} failed, {review.get('checks', {}).get('pending', 0)} pending`",
        f"- Acceptance: `{acceptance.get('total', 0)} total, {acceptance.get('passed', 0)} passed, {acceptance.get('failed', 0)} failed, {acceptance.get('pending', 0)} pending`",
        f"- Media evidence: `{media.get('total', 0)} total, {media.get('screenshots', 0)} screenshots`",
        f"- Diff files: `{diff.get('total_files', 0)}`",
    ]
    if media.get("items"):
        lines.extend(["", "### Media Evidence"])
        for item in media["items"]:
            lines.append(f"- {item.get('type')}: `{item.get('path')}`")
    if diff.get("stat"):
        lines.extend(["", "### Diff Stat", "", "```text", str(diff["stat"]), "```"])
    if review.get("failures"):
        lines.extend(["", "### Failing Checks"])
        for failure in review["failures"]:
            lines.append(f"- `{failure.get('name')}`: `{failure.get('status')}`")
    lines.extend(["", "Generated locally by TaskRail. No network post was attempted."])
    return "\n".join(lines) + "\n"


def command_queue(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)

    if args.queue_command == "status":
        snapshot = build_queue_snapshot(root)
        if args.json:
            print(json.dumps(snapshot, indent=2, sort_keys=True))
        else:
            for name in ("runnable", "blocked", "approval_waiting", "completed"):
                print(f"{name}: {snapshot['counts'][name]}")
        return 0

    if args.queue_command == "next":
        snapshot = build_queue_snapshot(root)
        runnable = snapshot["groups"]["runnable"]
        if not runnable:
            raise SystemExit("No runnable tasks.")
        selected = runnable[0]
        task_id = selected["id"]
        select_task(root, task_id)
        append_event(root, "queue_next_selected", {"task_id": task_id})
        if args.json:
            print(json.dumps({"selected": selected}, indent=2, sort_keys=True))
        else:
            print(f"Active task: {task_id}")
            print(f"role: {selected.get('worker_role') or '-'}")
            print(f"goal: {selected.get('goal')}")
        return 0

    if args.queue_command == "plan":
        snapshot = build_queue_snapshot(root)
        if not args.dry:
            raise SystemExit("Queue planning is dry-only. Use: taskrail queue plan --dry")
        plan = build_queue_plan(root, snapshot, args.limit)
        if args.json:
            print(json.dumps(plan, indent=2, sort_keys=True))
        else:
            print(f"plan: {state_path(root, QUEUE_PLAN_FILE)}")
            print(f"items: {len(plan['items'])}")
            for item in plan["items"]:
                adapter = item["expected_adapter"]["name"]
                readiness = "ready" if item["adapter_readiness"]["ready"] else "not_ready"
                context = "context" if item["context"]["available"] else "missing_context"
                print(f"{item['position']}. {item['task_id']} ({item['worker_role']}) {adapter} {readiness} {context} {item['goal']}")
                if item["adapter_readiness"]["blocking_reasons"]:
                    reason = "; ".join(item["adapter_readiness"]["blocking_reasons"])
                    print(f"   adapter_blocked: {reason}")
        return 0

    if args.queue_command == "dispatch":
        snapshot = build_queue_snapshot(root)
        plan = build_queue_plan(root, snapshot, limit=1)
        if args.preflight:
            preflight = build_queue_dispatch_preflight(root, plan, state_path(root, QUEUE_PLAN_FILE))
            if args.json:
                print(json.dumps(preflight, indent=2, sort_keys=True))
            else:
                state = "ready" if preflight["ready"] else "not-ready"
                print(f"preflight: {state}")
                print(f"plan: {preflight['plan_path']}")
                print(f"task: {preflight['selected_task_id'] or '-'}")
                if preflight["expected_adapter"]:
                    print(f"adapter: {preflight['expected_adapter']['name']}")
                if preflight["context"]:
                    print(f"context: {str(preflight['context']['available']).lower()}")
                print(f"would_dispatch: {str(preflight['would_dispatch']).lower()}")
                if preflight["blocking_reasons"]:
                    print("blocking reasons:")
                    for reason in preflight["blocking_reasons"]:
                        print(f"- {reason}")
                else:
                    print("blocking reasons: none")
            return 0 if preflight["ready"] else 1
        if args.dry_run:
            receipt = dispatch_queue_dry_run(root, plan, quiet=args.json, run_proof=args.proof)
        else:
            if not bool(read_proof_policy(root).get("allow_queue_dispatch", False)):
                raise SystemExit(
                    "Non-dry queue dispatch is disabled by policy. "
                    "Use --dry-run or run: taskrail policy set --allow-queue-dispatch"
                )
            receipt = dispatch_queue_adapter(root, plan, quiet=args.json, run_proof=args.proof)
        if args.json:
            print(json.dumps(receipt, indent=2, sort_keys=True))
        else:
            print(f"receipt: {receipt['receipt_path']}")
            print(f"task: {receipt['selected_task_id']}")
            if receipt.get("adapter_name"):
                print(f"adapter: {receipt['adapter_name']}")
            print(f"return_code: {receipt['return_code']}")
            print(receipt["proof_next_hint"])
        final_return_code = receipt.get("final_return_code", receipt["return_code"])
        return 0 if final_return_code == 0 else final_return_code

    if args.queue_command == "dispatches":
        if args.dispatches_command == "list":
            rows = [queue_dispatch_receipt_row(path) for path in queue_dispatch_receipt_paths(root)]
            rows = filter_queue_dispatch_rows(rows, task_id=args.task_id, status=args.status, proof_status=args.proof_status)
            payload = {
                "count": len(rows),
                "filters": {
                    "task_id": args.task_id,
                    "status": args.status,
                    "proof_status": args.proof_status,
                },
                "dispatches": rows,
            }
            if args.json:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                print_queue_dispatch_rows(rows, args.task_id, args.status, args.proof_status)
            return 0

        if args.dispatches_command == "show":
            receipt_path = resolve_queue_dispatch_receipt_path(root, args.receipt)
            receipt = read_json(receipt_path)
            payload = {"dispatch_id": receipt_path.parent.name, "receipt_path": str(receipt_path), "receipt": receipt}
            if args.json:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                row = queue_dispatch_receipt_row(receipt_path)
                print(f"dispatch: {row['dispatch_id']}")
                print(f"task: {row['selected_task_id']}")
                print(f"adapter: {row['adapter']}")
                print(f"status: {row['status']}")
                print(f"final_return_code: {row['final_return_code']}")
                print(f"proof_status: {row['proof_status'] or '-'}")
                if receipt.get("artifact_path"):
                    print(f"artifact_path: {receipt['artifact_path']}")
                if receipt.get("proof_path"):
                    print(f"proof_path: {receipt['proof_path']}")
                print(f"receipt: {row['receipt_path']}")
            return 0

        if args.dispatches_command == "prune":
            if not args.dry_run:
                raise SystemExit("Queue dispatch receipt pruning is dry-run only. Use: taskrail queue dispatches prune --dry-run")
            plan = build_queue_dispatch_prune_plan(root, args.keep)
            if args.json:
                print(json.dumps(plan, indent=2, sort_keys=True))
            else:
                print_queue_dispatch_prune_plan(plan)
            return 0

        if args.dispatches_command == "artifacts":
            receipt_path = resolve_queue_dispatch_receipt_path(root, args.receipt)
            receipt = read_json(receipt_path)
            payload = queue_dispatch_artifact_paths(receipt_path, receipt)
            if args.json:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                print_queue_dispatch_artifact_paths(payload)
            return 0

        if args.dispatches_command == "verify":
            receipt_path = resolve_queue_dispatch_receipt_path(root, args.receipt)
            receipt = read_json(receipt_path)
            payload = verify_queue_dispatch_receipt_paths(receipt_path, receipt)
            if args.json:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                print_queue_dispatch_integrity(payload)
            return 0 if payload["status"] == "pass" else 1

        if args.dispatches_command == "export":
            receipt_path = resolve_queue_dispatch_receipt_path(root, args.receipt)
            receipt = read_json(receipt_path)
            payload = export_queue_dispatch_receipt(root, receipt_path, receipt, args.raw)
            if args.json:
                print(json.dumps(payload, indent=2, sort_keys=True))
            else:
                print_queue_dispatch_export(payload)
            return 0

        if args.dispatches_command == "exports":
            if args.exports_command == "list":
                rows = queue_dispatch_export_rows(root)
                payload = {"count": len(rows), "exports": rows}
                if args.json:
                    print(json.dumps(payload, indent=2, sort_keys=True))
                else:
                    print_queue_dispatch_export_rows(rows)
                return 0
            if args.exports_command == "show":
                payload = show_queue_dispatch_export(root, args.export)
                if args.json:
                    print(json.dumps(payload, indent=2, sort_keys=True))
                else:
                    print_queue_dispatch_export_show(payload)
                return 0
            if args.exports_command == "prune":
                if not args.dry_run:
                    raise SystemExit("Queue dispatch export pruning is dry-run only. Use: taskrail queue dispatches exports prune --dry-run")
                plan = build_queue_dispatch_export_prune_plan(root, args.keep)
                if args.json:
                    print(json.dumps(plan, indent=2, sort_keys=True))
                else:
                    print_queue_dispatch_export_prune_plan(plan)
                return 0
            if args.exports_command == "delete":
                payload = delete_queue_dispatch_export(root, args.export)
                if args.json:
                    print(json.dumps(payload, indent=2, sort_keys=True))
                else:
                    print_queue_dispatch_export_delete(payload)
                return 0
            if args.exports_command == "deletions":
                if args.deletions_command == "list":
                    rows = queue_dispatch_export_deletion_rows(root)
                    payload = {"count": len(rows), "deletions": rows}
                    if args.json:
                        print(json.dumps(payload, indent=2, sort_keys=True))
                    else:
                        print_queue_dispatch_export_deletion_rows(rows)
                    return 0
                if args.deletions_command == "show":
                    payload = show_queue_dispatch_export_deletion(root, args.deletion)
                    if args.json:
                        print(json.dumps(payload, indent=2, sort_keys=True))
                    else:
                        print_queue_dispatch_export_deletion_show(payload)
                    return 0
                if args.deletions_command == "path":
                    payload = queue_dispatch_export_deletion_path_payload(root, args.deletion)
                    if args.json:
                        print(json.dumps(payload, indent=2, sort_keys=True))
                    else:
                        print(payload["receipt_path"])
                    return 0
                raise SystemExit("Unknown export deletions command")
            raise SystemExit("Unknown exports command")

        raise SystemExit("Unknown dispatches command")

    raise SystemExit("Unknown queue command")


def parse_acceptance_check(raw: str) -> dict[str, str]:
    if raw.startswith("profile:"):
        try:
            return profiles.parse_check(raw)
        except ValueError as exc:
            raise SystemExit(f"bad profile check {raw[:60]!r}: {exc}")
    if raw.startswith("cmd:"):
        command = raw.removeprefix("cmd:").strip()
        name = command.split()[0] if command else "command_check"
        return {"name": name, "type": "command", "command": command}
    if "::" in raw:
        name, command = raw.split("::", 1)
        return {"name": name.strip() or "command_check", "type": "command", "command": command.strip()}
    return {"name": raw, "type": "manual", "description": raw}


def should_exclude(path: Path, repo_root: Path) -> tuple[bool, str | None]:
    rel = path.relative_to(repo_root)
    parts = set(rel.parts)
    for excluded in DEFAULT_EXCLUDED_DIRS:
        excluded_parts = tuple(Path(excluded).parts)
        if rel.parts[: len(excluded_parts)] == excluded_parts or excluded in parts:
            return True, f"excluded path: {excluded}"
    if path.suffix in DEFAULT_EXCLUDED_SUFFIXES:
        return True, f"excluded suffix: {path.suffix}"
    return False, None


def command_context(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    context_path, manifest = write_context(root, getattr(args, "task_id", None), Path(args.repo).resolve(), args.max_file_bytes, args.max_excluded)
    print(f"Wrote {context_path} with {manifest['included_count']} included files")
    return 0


def write_context(root: Path, task_id: str | None, repo: Path, max_file_bytes: int = 250_000, max_excluded: int = 200) -> tuple[Path, dict[str, Any]]:
    if not repo.exists() or not repo.is_dir():
        raise SystemExit(f"Repo path is not a directory: {repo}")

    included: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    total_bytes = 0

    for path in sorted(repo.rglob("*")):
        if not path.is_file():
            continue
        is_excluded, reason = should_exclude(path, repo)
        rel = str(path.relative_to(repo))
        if is_excluded:
            excluded.append({"path": rel, "reason": reason or "excluded"})
            continue
        size = path.stat().st_size
        if size > max_file_bytes:
            excluded.append({"path": rel, "reason": f"larger than {max_file_bytes} bytes"})
            continue
        included.append(
            {
                "path": rel,
                "bytes": size,
                "sha256": file_sha256(path),
            }
        )
        total_bytes += size

    manifest = {
        "created_at": utc_now(),
        "repo": str(repo),
        "included_count": len(included),
        "excluded_count": len(excluded),
        "included_bytes": total_bytes,
        "max_file_bytes": max_file_bytes,
        "included": included,
        "excluded": excluded[:max_excluded],
        "excluded_truncated": max(0, len(excluded) - max_excluded),
    }
    task = chosen_task(root, task_id)
    context_path = task_artifact_path(root, CONTEXT_MANIFEST, task["id"])
    write_json(context_path, manifest)
    mirror_active(root, task["id"], CONTEXT_MANIFEST, context_path)
    append_event(
        root,
        "context_manifest_created",
        {
            "repo": str(repo),
            "included_count": len(included),
            "excluded_count": len(excluded),
        },
    )
    return context_path, manifest


def pid_alive(pid) -> bool:
    """True if a process with this id exists on this machine (best effort; never raises)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        # explicit prototypes: HANDLE is pointer-sized, and ctypes' default int return would truncate it on 64-bit Windows
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = wintypes.DWORD()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def runner_is_gone(ex: dict[str, Any]) -> bool:
    """False when the runner is alive, or was started on another machine (cannot tell)."""
    host = ex.get("runner_host")
    return not (ex.get("runner_pid") is None or (host and host != platform.node()) or pid_alive(ex.get("runner_pid")))


def count_late_usage(root: Path, task: dict[str, Any]) -> None:
    """The worker of an interrupted run may live on and report more. Changes only this copy of the task: the next run saves it."""
    if (task.get("execution") or {}).get("interrupted_usage"):
        usagefile.late(task["execution"], task_artifact_dir(root, task["id"]) / ARTIFACTS_DIR)
        usagefile.late(task["execution"].get("money") or {}, task_artifact_dir(root, task["id"]) / ARTIFACTS_DIR, money.FILE)


def recover_interrupted(root: Path, task: dict[str, Any]) -> dict[str, Any]:
    """A run marks the task 'running' and records the runner's pid. If the runner died (kill -9, reboot, power loss) the task would stay
    'running' forever and look busy. Detect that, record it as an event and a checkpoint, and leave the task re-runnable.
    Never touches a run whose runner is still alive."""
    ex = task.get("execution", {})
    if ex.get("state") != "running":
        count_late_usage(root, task)
        return task
    if not runner_is_gone(ex):
        return task
    try:
        with writers.task_lock(state_path(root), task["id"], wait=0):
            stored = read_json(task_file_path(root, task["id"]))  # another command may have recovered it, or started it again, meanwhile
            return _record_interrupted(root, stored) if stored.get("execution", {}).get("state") == "running" and runner_is_gone(stored["execution"]) else stored
    except writers.TaskBusy:
        return task


def _record_interrupted(root: Path, task: dict[str, Any]) -> dict[str, Any]:
    ex = task["execution"]
    writers.clean(root, state_path(root))
    now = utc_now()
    ex["state"] = "interrupted"
    run_id = ex.get("current_run_id")
    if run_id:  # what the worker had reported by then was spent; the rest is unknown. Counted once, by run id
        usage = usagefile.read(task_artifact_dir(root, task["id"]) / ARTIFACTS_DIR / run_id / "usage.json", stopped=True)
        usagefile.interrupted(ex, run_id, usage)
        money.book(ex, run_id, task_artifact_dir(root, task["id"]) / ARTIFACTS_DIR / run_id, usage, interrupted=True)
    ex["last_checkpoint"] = {
        "timestamp": now,
        "latest_action": "run interrupted: the runner process is gone",
        "new_durable_state_produced": False,
        "artifacts_touched": [],
        "observed_blocker": f"runner pid {ex.get('runner_pid')} of run {ex.get('current_run_id')} no longer exists; worker pid {ex.get('worker_pid')} may still be running and should be checked",
        "next_intended_action": "re-run the task, or review the partial artifacts of the interrupted run",
        "idle_or_looping_signal": False,
    }
    task["updated_at"] = now
    save_task(root, task)
    append_event(root, "run_interrupted", {"task_id": task["id"], "run_id": ex.get("current_run_id"), "runner_pid": ex.get("runner_pid"), "worker_pid": ex.get("worker_pid")})
    append_notification(root, "task_interrupted", task["id"], {"state": "interrupted", "run_id": ex.get("current_run_id")})
    return task


def require_intact_contract(root: Path, task: dict[str, Any], freeze: bool = True) -> None:
    """Freeze legacy tasks on first use; refuse to dispatch when the success definition was edited after freezing."""
    state = state_path(root)
    if not verify.latest_contract(state, task["id"]):
        if freeze:
            verify.freeze_contract(state, task, reason="frozen at first dispatch (task predates contracts)")
        return
    probs = [p for p in verify.contract_problems(state, task) if "task definition changed" in p or "own hash" in p or "seal" in p]
    if probs:
        raise SystemExit("Refusing to dispatch: " + "; ".join(probs))


def prepare_dispatch(root: Path, task: dict[str, Any], activate: bool = False, make_context: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Every check that must hold before a task is started, for `run` and `queue dispatch` alike. Returns (task, context).
    activate=True makes the task the active one, but only after it is known not to be running: its files belong to that run."""
    task = recover_interrupted(root, task)
    if task.get("execution", {}).get("state") == "running":
        raise SystemExit(f"task {task['id']} is already running (runner pid {task['execution'].get('runner_pid')}); wait for it or stop it first")
    if activate:
        select_task(root, task["id"])
    manifest = task_manifest_path(root, task)
    if make_context and not manifest.exists():  # only a missing list is made; an existing one is never replaced here
        enforce_dependency_gate(root, task)
        require_intact_contract(root, task)
        made = write_context(root, task["id"], root)[1]
        print(f"No context list yet: created one ({made['included_count']} files).")
    context = read_json(manifest)
    enforce_dependency_gate(root, task)
    validate_runnable_task(task, context)
    require_intact_contract(root, task)
    return task, context


def refuse_shared_files(root: Path, task: dict[str, Any], adapter: dict[str, Any]) -> None:
    why = writers.refusal(root, state_path(root), task["id"], adapter.get("name"), adapter.get("command"))
    if why:
        raise SystemExit(why)


def dispatch_refusals(root: Path, selected: dict[str, Any]) -> list[str]:
    """What `queue dispatch` would refuse for this planned task, found without writing anything. Uses the same checks as prepare_dispatch."""
    out: list[str] = []
    task = read_json(task_file_path(root, selected["task_id"]))
    ex = task.get("execution", {})
    if ex.get("state") == "running" and not runner_is_gone(ex):
        out.append(f"task {task['id']} is already running (runner pid {ex.get('runner_pid')})")
    adapter = selected.get("expected_adapter") or {}
    if adapter.get("name") in {None, "", "dry-run", "shell"} or adapter.get("command") == "dry-run":
        out.append("queue dispatch needs a named adapter with a command; shell and dry-run are not dispatched")
    own = task_artifact_path(root, CONTEXT_MANIFEST, task["id"])
    with writers.active_lock(state_path(root)):
        manifest = own if own.exists() or active_task_id(root) != task["id"] else state_path(root, CONTEXT_MANIFEST)
        context = read_json(manifest) if manifest.exists() else None
    budget = ex.get("budget") or {}

    count_late_usage(root, task)

    def tokens_left() -> None:
        if budget.get("max_tokens") is not None and int(ex.get("tokens_used", 0)) >= int(budget["max_tokens"]):
            raise SystemExit(f"token budget exhausted ({ex.get('tokens_used')} of {budget['max_tokens']} tokens used)")
        if money.left(ex) == 0:
            raise SystemExit(f"dollar budget exhausted ({money.line(ex)})")

    for check in (lambda: enforce_dependency_gate(root, task), lambda: validate_runnable_task(task, context) if context else None,
                  lambda: require_intact_contract(root, task, freeze=False), tokens_left, lambda: refuse_shared_files(root, task, adapter),
                  lambda: authorization.require_command(root, task, adapter.get("command"))):
        try:
            check()
        except SystemExit as exc:
            out.append(str(exc))
    return out


def chosen_task(root: Path, task_id: str | None) -> dict[str, Any]:
    """The task named with --task, else the active one."""
    return read_json(task_file_path(root, task_id)) if task_id else read_task(root)


@one_at_a_time
def command_run(args: argparse.Namespace) -> int:
    root = current_root()
    task, context = prepare_dispatch(root, chosen_task(root, args.locked_task), activate=bool(getattr(args, "task_id", None)), make_context=True)

    if args.dry:
        return run_dry(root, task, context)

    if not args.adapter:
        raise SystemExit("Use --dry or provide --adapter <name> for a controlled live command run.")

    if args.instructions is not None:  # the worker agent the user approved; the text never reaches a shell
        if args.command or args.adapter not in ("shell", "openclaw"):
            raise SystemExit("--instructions goes with the approved worker: use it without --command and with --adapter shell.")
        note = task_artifact_dir(root, task["id"]) / f"instructions-{time.time_ns()}.txt"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(args.instructions, encoding="utf-8")
        return run_adapter(root, task, context, adapter="openclaw", command=authorization.worker_command(root, task, note), authorized=True)

    require_model_bundle_if_needed(root, args.adapter)

    command = resolve_adapter_command(root, args.adapter, args.command, task["execution"].get("agent_command"))
    if not command or command == "dry-run":
        raise SystemExit("No worker command configured. Use --command '...' or create task with --agent-command.")

    return run_adapter(root, task, context, adapter=args.adapter, command=command)


MODEL_ADAPTERS = {"codex", "gemini", "local-agent"}


def require_model_bundle_if_needed(root: Path, adapter: str) -> None:
    if adapter not in MODEL_ADAPTERS:
        return
    missing = [
        str(active_or_legacy_artifact_path(root, name))
        for name in (BUNDLE_MANIFEST, BUNDLE_PROMPT)
        if not active_or_legacy_artifact_path(root, name).exists()
    ]
    if missing:
        raise SystemExit(
            f"Adapter '{adapter}' requires an input bundle. Missing: {', '.join(missing)}. "
            "Run: taskrail bundle create"
        )


def model_bundle_readiness(root: Path, adapter: str) -> dict[str, Any]:
    files = [
        str(active_or_legacy_artifact_path(root, name))
        for name in (BUNDLE_MANIFEST, BUNDLE_PROMPT)
    ]
    missing = [path for path in files if not Path(path).exists()]
    return {
        "required": adapter in MODEL_ADAPTERS,
        "files": files if adapter in MODEL_ADAPTERS else [],
        "missing": missing if adapter in MODEL_ADAPTERS else [],
        "ready": adapter not in MODEL_ADAPTERS or not missing,
    }


def build_adapter_readiness(root: Path, adapter: str, adapters: dict[str, Any], adapters_path: Path) -> dict[str, Any]:
    configured = adapter in adapters
    config = adapters.get(adapter, {}) if configured else {}
    command = config.get("command")
    policy = read_proof_policy(root)
    queue_dispatch_allowed = bool(policy.get("allow_queue_dispatch", False))
    bundle = model_bundle_readiness(root, adapter)
    blocking_reasons: list[str] = []

    if not configured:
        blocking_reasons.append("adapter is not configured")
    if configured and not command:
        blocking_reasons.append("adapter command is missing")
    if not queue_dispatch_allowed:
        blocking_reasons.append("queue dispatch is disabled by policy")
    if bundle["missing"]:
        blocking_reasons.append("model adapter input bundle is missing")

    return {
        "adapter": adapter,
        "configured": configured,
        "ready": not blocking_reasons,
        "command": command,
        "command_source": str(adapters_path) if configured else None,
        "policy": {
            "allow_queue_dispatch": queue_dispatch_allowed,
        },
        "bundle": bundle,
        "blocking_reasons": blocking_reasons,
    }


def validate_runnable_task(task: dict[str, Any], context: dict[str, Any]) -> None:
    missing: list[str] = []
    if not task.get("goal"):
        missing.append("task.goal")
    if not task.get("stop_conditions"):
        missing.append("task.stop_conditions")
    execution = task.get("execution") or {}
    budget = execution.get("budget") or {}
    for key in ("max_tokens", "max_minutes", "max_no_progress_checkpoints"):
        if budget.get(key) is None:
            missing.append(f"task.execution.budget.{key}")
    if context.get("included_count") is None:
        missing.append("context.included_count")
    if missing:
        raise SystemExit(f"Run refused. Missing required fields: {', '.join(missing)}")


def resolve_adapter_command(root: Path, adapter: str, override: str | None, task_command: str | None) -> str | None:
    if adapter == "shell":
        if not bool(read_proof_policy(root).get("allow_shell_adapter", True)):
            raise SystemExit("Shell adapter is disabled by policy. Configure a named adapter instead.")
        return override or task_command

    adapters = read_json_optional(state_path(root, ADAPTERS_FILE), {"adapters": {}})
    configured = adapters.get("adapters", {}).get(adapter)
    if not configured:
        raise SystemExit(f"Unknown adapter '{adapter}'. Configure it first or use --adapter shell.")

    configured_command = configured.get("command")
    if override:
        return override
    if configured_command:
        return configured_command
    return task_command


def run_dry(root: Path, task: dict[str, Any], context: dict[str, Any]) -> int:
    checkpoint = {
        "timestamp": utc_now(),
        "latest_action": "dry-run worker inspected task and context manifest",
        "new_durable_state_produced": True,
        "artifacts_touched": [TASK_SPEC, CONTEXT_MANIFEST, EVENT_LOG],
        "observed_blocker": None,
        "next_intended_action": "produce proof packet",
        "idle_or_looping_signal": False,
    }
    task["updated_at"] = checkpoint["timestamp"]
    task["execution"]["state"] = "checkpointed"
    task["execution"]["last_checkpoint"] = checkpoint
    write_task(root, task)
    append_event(
        root,
        "dry_run_checkpointed",
        {
            "task_id": task["id"],
            "included_files": context["included_count"],
            "state": "checkpointed",
        },
    )
    print("Dry run checkpointed. No external API calls were made.")
    return 0


def _record_worker_pid(root: Path, task: dict[str, Any], pid: int) -> None:
    task["execution"]["worker_pid"] = pid
    save_task(root, task)


def run_adapter(root: Path, task: dict[str, Any], context: dict[str, Any], adapter: str, command: str, authorized: bool = False) -> int:
    boxed = isolation.required(root, task)
    if boxed and not authorized:
        raise SystemExit("Isolation required: this task may run only in an OpenShell sandbox, and this command would run on this machine. Nothing was started. "
                         "Start the approved worker agent instead: --instructions, without --command.")
    if not authorized:
        authorization.require_command(root, task, command)  # every live worker start, `run` and queue alike, passes here
    run_id = f"run-{time.time_ns()}-{uuid.uuid4().hex[:8]}"  # unique also between projects and machines whose receipts are read together
    seen = (task.get("execution", {}).get("last_run") or {}).get("id")
    with isolation.turn(root, task), writers.task_lock(state_path(root), task["id"]), writers.claim(root, state_path(root), task["id"], run_id, max(0.1, float(task["execution"]["budget"]["max_minutes"]) * 60), adapter, command,
                       task_artifact_path(root, BUNDLE_DIR, task["id"])) as held:
        if held.cwd != root and not authorized and authorization.from_agent():
            authorization.require_same_files(root, held.cwd, command, task["id"])
        stored = read_json_optional(task_file_path(root, task["id"]))
        if stored and (stored.get("execution", {}).get("last_run") or {}).get("id") != seen:
            raise SystemExit(f"task {task['id']} was run by another command a moment ago. Nothing was started; look at the result, then run it again if needed.")
        code = _run_adapter(root, task, context, adapter, command, authorized, run_id, held)
    if not is_active(root, task["id"]):
        print(f"note: this task is not the active one now. For this one use: taskrail proof --task {task['id']} --check-acceptance --strict")
    return code


def _run_adapter(root: Path, task: dict[str, Any], context: dict[str, Any], adapter: str, command: str, authorized: bool, run_id: str, held: writers.Claim) -> int:
    budget = task["execution"]["budget"]
    timeout_seconds = max(0.1, float(budget["max_minutes"]) * 60)
    max_tokens = budget.get("max_tokens")
    tokens_used = int(task["execution"].get("tokens_used", 0))
    spent = f"token budget exhausted ({tokens_used} of {max_tokens} tokens used)" if max_tokens is not None and tokens_used >= int(max_tokens) else \
        f"dollar budget exhausted ({money.line(task['execution'])})" if money.left(task["execution"]) == 0 else None
    if spent:
        unpriced = (task["execution"].get("last_run") or {}).get("cost_note")
        if unpriced:
            print(unpriced)
        # refuse to start: the task already spent its token budget in earlier runs
        task["execution"]["state"] = "blocked"
        task["execution"]["last_checkpoint"] = {
            "timestamp": utc_now(),
            "latest_action": "run refused before start",
            "new_durable_state_produced": False,
            "artifacts_touched": [],
            "observed_blocker": spent,
            "next_intended_action": "human review, then `taskrail budget` with a higher limit",
            "idle_or_looping_signal": False,
        }
        task["updated_at"] = utc_now()
        save_task(root, task)
        append_notification(root, "task_blocked", task["id"], {"state": "blocked", "observed_blocker": spent.partition(" (")[0]})
        append_event(root, "worker_refused", {"task_id": task["id"], "reason": spent.partition(" (")[0], "tokens_used": tokens_used})
        if money.overrun_text(task["execution"]):
            print(money.overrun_text(task["execution"]))
        print(f"Run refused: {spent}. Nothing was started.\n" + how_to_continue(task, spent))
        return 2
    started_at = utc_now()
    artifact_dir = task_artifact_dir(root, task["id"]) / ARTIFACTS_DIR / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = artifact_dir / "stdout.txt"
    stderr_path = artifact_dir / "stderr.txt"
    meta_path = artifact_dir / "run.json"
    usage_path = artifact_dir / "usage.json"
    # Workers that can count tokens (e.g. taskrail-router) read the remaining budget from
    # TASKRAIL_MAX_TOKENS, stop before a call that would exceed it, and write {"tokens": N} to
    # TASKRAIL_USAGE_FILE. TaskRail adds N to task.execution.tokens_used and refuses later runs at the cap.
    # The worker is on the other side of the trust boundary: it never inherits the signing key or seal directory,
    # and it is marked so that `approve` and other human decisions refuse to run inside it (taskrail/boundary.py).
    worker_env = boundary.child_env("worker", extra={"TASKRAIL_USAGE_FILE": str(usage_path), **held.env})
    worker_env.setdefault("PYTHONIOENCODING", "utf-8")
    worker_env["TASKRAIL_RUN_SECONDS"] = str(max(1, round(timeout_seconds)))  # for the approved OpenClaw agent, see authorization.worker_argv
    worker_env.pop("TASKRAIL_AGENT_SESSION", None)
    session = authorization.agent_session(task["id"], f"taskrail-{uuid.uuid4().hex[:10]}") if adapter == "openclaw" else None  # known here, so that it can be ended when the run is over
    if session:
        worker_env["TASKRAIL_AGENT_SESSION"] = session["id"]
    # `taskrail-usage-wrap` stands next to this Python. A server started by its full path has not got that folder on PATH.
    # Last, so that it never replaces a program the user already has.
    worker_env["PATH"] = os.pathsep.join(p for p in (worker_env.get("PATH"), os.path.dirname(sys.executable)) if p)
    if max_tokens is not None:
        worker_env["TASKRAIL_MAX_TOKENS"] = str(max(0, int(max_tokens) - tokens_used))
    worker_env.pop(money.LIMIT, None)
    if money.left(task["execution"]) is not None:
        worker_env[money.LIMIT] = f"{money.left(task['execution']) / 1e6:.6f}"
        warning = dollar_warning(command, adapter)
        if warning:
            print(warning, file=sys.stderr, flush=True)

    # Optional Zen hardware diagnostics (advisory unless TASKRAIL_ZEN=enforce). Absent or incompatible Zen: no change.
    from . import zen as zenmod
    zen_mode, zen_rec, zen_t0 = zenmod.mode(), None, time.perf_counter()
    if zen_mode != "off":
        zen_rec = zenmod.check(workers=1, workspace=root)
        zen_rec["run_id"] = run_id
        zen_rec["economic"] = zenmod.economic_allowance(task)
        defer = None
        if zen_mode == "enforce":
            if not zen_rec.get("available"):
                defer = f"hardware limit unavailable ({zen_rec.get('reason')})"
            elif zen_rec["economic"]["remaining"] is None:
                defer = "economic authorization unavailable (" + zen_rec["economic"]["unknown"][0] + ")"
            elif zen_rec["economic"]["remaining"] <= 0:
                defer = "economic authorization exhausted"
        zen_rec["integration_ms"] = round((time.perf_counter() - zen_t0) * 1000, 1)
        if defer:
            zen_rec.update(used="deferred before start", deferred=defer)
            write_json(meta_path, {"run_id": run_id, "adapter": adapter, "command": command, "state": "deferred", "zen": zen_rec})
            append_event(root, "worker_deferred", {"task_id": task["id"], "run_id": run_id, "reason": defer})
            print(f"Run deferred (TASKRAIL_ZEN=enforce): {defer}. Nothing was started. Set TASKRAIL_ZEN=auto for advisory mode.", file=sys.stderr)
            return zenmod.EXIT_DEFER
        if zen_mode == "enforce":
            zen_rec["used"] = "enforced: the worker runs under `zen queue` (waits for headroom, reserves it)"
        elif zen_rec.get("available"):
            zen_rec["used"] = "advisory: recorded only, nothing waited or reserved"
            if zen_rec["decision"] == "wait":
                print(f"zen (advisory): {zen_rec['workers_fit']} of 1 worker fits now ({', '.join(zen_rec.get('reasons') or []) or 'low headroom'}); "
                      "running anyway. TASKRAIL_ZEN=enforce waits for headroom instead.", file=sys.stderr)
        else:
            zen_rec["used"] = "not used: " + str(zen_rec.get("reason"))

    if not authorized:
        authorization.require_command(root, task, command)  # again: the hardware probe above can take seconds
    unclosed = close_sessions(root, task)
    if unclosed:
        held.never_ran()
        print(f"Run refused: {unclosed}", file=sys.stderr)
        return 2
    box = None
    if isolation.required(root, task):
        try:
            box = isolation.prepare(root, task, context, session, worker_env)
        except (isolation.Problem, OSError) as exc:
            held.never_ran()
            append_event(root, "worker_refused", {"task_id": task["id"], "reason": f"isolation required: {exc}"})
            print(f"Isolation required, but not available: {exc}. Nothing was started, and nothing runs outside the sandbox instead. See: taskrail isolate --check", file=sys.stderr)
            return 2
        session["isolated"] = True
    hold = authorization.Hold()
    source = authorization.begin(root, task, None if authorized else command, held.cwd, hold)
    before = json.loads(json.dumps(task["execution"]))
    task["execution"]["state"] = "running"
    task["execution"]["adapter"] = adapter
    task["execution"]["agent_command"] = command
    task["execution"]["current_run_id"] = run_id
    task["execution"]["runner_pid"] = os.getpid()
    task["execution"]["runner_host"] = platform.node()
    task["execution"].pop("worker_pid", None)
    if session:  # before the start: if TaskRail is killed, the next run or check still ends this session
        task["execution"]["open_sessions"] = [session]
    task["updated_at"] = started_at
    save_task(root, task)
    append_event(root, "worker_started", {"task_id": task["id"], "adapter": adapter, "run_id": run_id})

    killed = False
    run_t0 = time.perf_counter()
    try:
        from .shell import run_tree, shell_argv  # on timeout the whole worker tree is killed, never just the shell
        worker_argv, worker_shell, _label = shell_argv(command)  # same executor as acceptance checks (issue #5)
        if zen_mode == "enforce" and zen_rec and zen_rec.get("available"):
            if worker_shell:  # Zen runs an argv, never a shell string: name the platform shell explicitly
                worker_argv = ["cmd", "/c", command] if os.name == "nt" else ["/bin/sh", "-c", command]
            # the queue may wait: at its turn the gate checks that this run still exists and, for an agent, the permission again
            worker_argv = authorization.launch_argv(task, command, project=root, agent=authorization.from_agent() and not authorized, source=source)
            worker_argv, worker_shell = zenmod.queue_argv(zen_rec["zen_path"], run_id, worker_argv, zen_rec["mib"], zen_rec["cores"], zenmod.wait_s()), False
            hold.release()  # not during the wait; the gate compares the files again and holds them itself
        # launched with the worker's own environment (signing credentials removed); nothing it starts outlives it
        completed = run_tree(worker_argv, shell=worker_shell, cwd=held.cwd, env=worker_env, timeout=timeout_seconds,
                             on_start=lambda pid: (held.worker(pid), _record_worker_pid(root, task, pid)))
        return_code = completed.returncode
        stdout = completed.stdout
        stderr = completed.stderr
        lifecycle = completed
    except subprocess.TimeoutExpired as exc:
        killed = True
        return_code = None
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode(errors="replace")
        lifecycle = exc
    finally:
        hold.release()
    leftover = list(getattr(lifecycle, "leftover", None) or [])
    containment = getattr(lifecycle, "containment", None)
    if leftover and not killed:
        print(f"note: the worker exited but left {len(leftover)} process(es) running "
              f"({', '.join(sorted({x.get('name') or '?' for x in leftover})[:5])}); "
              + ("they were stopped (set TASKRAIL_KEEP_BACKGROUND=1 to allow background processes)." if getattr(lifecycle, "leftover_stopped", False)
                 else "not all of them could be found and stopped here; look for them yourself." if any(x.get("pid") is None for x in leftover)
                 else "they were left running (TASKRAIL_KEEP_BACKGROUND is set)."), file=sys.stderr)

    stdout_path.write_text(stdout or "", encoding="utf-8")
    stderr_path.write_text(stderr or "", encoding="utf-8")
    run_elapsed = round(time.perf_counter() - run_t0, 3)
    zen_receipt = None
    if zen_mode == "enforce" and zen_rec and zen_rec.get("available"):
        zen_receipt = zenmod.receipt_for(zen_rec["zen_path"], run_id)
        if zen_receipt and zen_receipt.get("status") == "timeout":  # Zen never launched it: deferred, not a worker failure
            held.never_ran()
            zen_rec.update(used="deferred by zen queue (no headroom within the wait)", deferred="no hardware headroom", receipt=zen_receipt)
            task["execution"]["state"] = "draft" if task["execution"].get("state") == "running" else task["execution"]["state"]
            task["execution"].pop("current_run_id", None)
            save_task(root, task)
            write_json(meta_path, {"run_id": run_id, "adapter": adapter, "command": command, "state": "deferred", "zen": zen_rec})
            append_event(root, "worker_deferred", {"task_id": task["id"], "run_id": run_id, "reason": "zen queue: no headroom"})
            print(f"Run deferred: Zen found no hardware headroom within {zenmod.wait_s():.0f} s. Nothing ran.", file=sys.stderr)
            return zenmod.EXIT_DEFER

    refused = authorization.refusal_file(usage_path)
    if refused.exists():  # the permission ended between the request and the start
        reason = refused.read_text(encoding="utf-8")
        held.never_ran()
        task["execution"] = {**before, "state": "draft" if before.get("state") == "running" else before.get("state", "draft")}
        task["execution"].pop("current_run_id", None)
        save_task(root, task)
        write_json(meta_path, {"run_id": run_id, "adapter": adapter, "command": command, "state": "refused", "reason": reason, "zen": zen_rec})
        append_event(root, "worker_refused", {"task_id": task["id"], "run_id": run_id, "reason": reason})
        print(f"Run refused before the worker started. {reason}", file=sys.stderr)
        return 2

    if session:
        authorization.saw_session(session, stdout)
        task["execution"]["open_sessions"] = [session]
        unclosed = close_sessions(root, task, box and (lambda key: isolation.collect(root, held.cwd, task, box, key, run_id, artifact_dir, (started_at, utc_now()), worker_env)))
        if unclosed:
            print("note: " + unclosed, file=sys.stderr)

    # The token count comes from the worker itself, so it is checked before it is believed. A report that cannot be
    # true (negative, not a number) never lowers the total: on a capped task it uses up the rest of the budget, so the
    # next run is refused until a human looks. A worker that reports nothing is not counted at all, which is why the cap
    # binds only reporting workers; that is recorded per run instead of being silently treated as zero.
    usage = usagefile.read(usage_path, stopped=killed)
    run_tokens, usage_problem = usage["tokens"], usage["problem"]
    usagefile.tidy(usage_path)
    usagefile.book(task["execution"], run_id, usage, max_tokens)
    cost = money.book(task["execution"], run_id, artifact_dir, usage, stopped=killed)
    count_late_usage(root, task)
    tokens_used = int(task["execution"].get("tokens_used", 0) or 0)
    if usage_problem:
        print(f"warning: the worker's token report was rejected ({usage_problem})."
              + (" The task's remaining token budget is treated as used; after a review, `taskrail budget --max-tokens N` allows more." if max_tokens is not None else ""), file=sys.stderr)
    elif usage["status"] == "unreported":
        print("note: this worker reported no token usage, so its use is unknown" + (" and nothing was counted against --max-tokens. The token cap binds only "
              "workers that report (taskrail-router, taskrail-usage-wrap); the time limit still applied." if max_tokens is not None else ".")
              + ' A script that calls no model can say so: write {"tokens": 0} to the file named by TASKRAIL_USAGE_FILE (docs/WORKER_USAGE.md).', file=sys.stderr)

    held.deliver("the worker was stopped at its time limit" if killed else f"the worker ended with exit code {return_code}" if return_code else None)
    if held.discarded:
        print(f"note: the worker also changed {len(held.discarded)} path(s) that the task did not declare; they were discarded with its private copy: "
              + ", ".join(held.discarded[:5]), file=sys.stderr)
    state, checkpoint = classify_run_result(
        task=task,
        command=command,
        return_code=return_code,
        killed=killed,
        stdout=stdout or "",
        stderr=stderr or "",
        stdout_path=stdout_path,
        stderr_path=stderr_path,
    )
    if held.conflict:
        state = "blocked"
        checkpoint.update(observed_blocker=f"conflict: {held.conflict}", new_durable_state_produced=False, next_intended_action="run the task again")
        print(f"Conflict: {held.conflict}.", file=sys.stderr)
    elif held.undelivered:
        if state not in {"killed", "blocked"}:
            state = "blocked"
            checkpoint.update(observed_blocker=held.undelivered, new_durable_state_produced=False, next_intended_action="run the task again")
        print(f"Private copy: {held.undelivered}.", file=sys.stderr)
    error = verdict.error_line(stdout, stderr) if return_code else ""
    cost_note = next((x for x in (stderr or "").splitlines() if x.startswith("note: the cost of this run is unknown: ")), None)
    if cost_note and cost and cost["charged"]:
        cost_note = f"{cost_note[:400]} Counted against the dollar limit for it: {money.usd(cost['charged'])}."
    cause, over = (None, over_budget(task["execution"], None, "")[1]) if killed else over_budget(task["execution"], return_code, (stdout or "") + "\n" + (stderr or ""))
    if cause == "no_price":
        checkpoint.update(observed_blocker=over, next_intended_action="give the worker a model with a known price")
    elif cause:
        checkpoint.update(observed_blocker=f"over budget: {over}", next_intended_action="review what was done, then `taskrail budget` with a higher limit")
    copied = {} if held.cwd == root else {"private_copy": True, "discarded_changes": held.discarded[:50], "discarded_count": len(held.discarded), "conflict": held.conflict, "not_delivered": held.undelivered}
    task["execution"]["state"] = state
    task["execution"]["last_checkpoint"] = checkpoint
    task["execution"]["last_run"] = {
        "id": run_id,
        "adapter": adapter,
        "command": command,
        "started_at": started_at,
        "finished_at": checkpoint["timestamp"],
        "return_code": return_code,
        "ended": "time_limit" if killed else cause if cause else "crashed" if return_code else "finished",
        **({"error": error} if error else {}),
        **({"limit": over} if over and cause != "no_price" else {}),
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
        "meta_path": str(meta_path),
        "tokens": run_tokens,
        "tokens_reported": run_tokens is not None,
        "usage_status": usage["status"],
        "usd": cost["tokens"] / 1e6 if cost and cost["tokens"] is not None else None,
        "usd_status": cost["status"] if cost else None,
        "billing": cost["billing"] if cost else None,
        **({"cost_note": cost_note[:500]} if cost_note else {}),
        **({"limit_reached": over} if over and cause != "no_price" else {}),
        **({"usage_problem": usage_problem} if usage_problem else {}),
        **({"leftover_processes": leftover[:20]} if leftover else {}),
        **copied,
    }
    task["updated_at"] = checkpoint["timestamp"]
    save_task(root, task)

    meta = {
        "run_id": run_id,
        "adapter": adapter,
        "command": command,
        "argv_preview": shlex.split(command),
        "state": state,
        "return_code": return_code,
        "started_at": started_at,
        "finished_at": checkpoint["timestamp"],
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
        "context_included_files": context["included_count"],
        "tokens": run_tokens,
        "usage_status": usage["status"],
        "tokens_used_total": tokens_used,
        "max_tokens": max_tokens,
        "cost": money.summary(task["execution"]),
        **({"limit_reached": over} if over and cause != "no_price" else {}),
        "over_budget": money.overrun(task["execution"]),
        "usage_problem": usage_problem,
        "process_containment": containment,
        "leftover_processes": leftover[:20],
        **copied,
    }
    if zen_rec is not None:
        meta["zen"] = zen_rec
        meta["resources"] = {  # only what was actually measured; None = not measured
            "tokens": run_tokens,
            "usd": _usage_usd(usage_path),
            "elapsed_s": run_elapsed,
            "scheduling_delay_s": zen_receipt.get("wait_s") if zen_receipt else None,
            "tree_peak_bytes": zen_receipt.get("peak_bytes") if zen_receipt else None,
            "cpu_s": zen_receipt.get("cpu_s") if zen_receipt else None,
            "interrupted": (zen_receipt.get("status") in ("interrupted", "signal", "cancelled")) if zen_receipt else None,
            "source": "zen queue receipt" if zen_receipt else "taskrail only (advisory mode does not measure the process tree)",
        }
        if zen_receipt:
            zen_rec["receipt"] = zen_receipt
    write_json(meta_path, meta)
    mirror_active(root, task["id"], f"{ARTIFACTS_DIR}/{run_id}", artifact_dir)
    if state in {"blocked", "looping", "killed"}:
        append_notification(
            root,
            "task_blocked",
            task["id"],
            {
                "state": state,
                "run_id": run_id,
                "observed_blocker": checkpoint.get("observed_blocker"),
            },
        )
    append_event(
        root,
        "worker_finished",
        {"task_id": task["id"], "run_id": run_id, "state": state, "return_code": return_code},
    )
    named = "" if is_active(root, task["id"]) else f" --task {task['id']}"
    print(verdict.ending(state, return_code, killed, timeout_seconds, error, stderr_path, named, checkpoint.get("observed_blocker"), cause))
    print(f"Run {run_id}. Artifacts: {artifact_dir}")
    print(f"Worker tokens reported for this task so far: {usagefile.line(task['execution'], max_tokens)}")
    if money.cap(task["execution"]) is not None or money.summary(task["execution"])["usd"] is not None:
        print(f"Worker cost of this task so far: {money.line(task['execution'])}")
    if cost_note:
        print(cost_note)
    if over and cause != "no_price":
        unfinished = (killed or bool(return_code)) and "turn had ended" not in over
        passed = money.overrun_text(task["execution"])
        if passed:
            print(passed)
        how = "STOPPED at the time limit. Also used up: the" if killed else "STOPPED at the" if cause and cause != "over" else \
            f"The worker ended with exit code {return_code}. Also used up: the" if return_code and cause != "over" else "The worker had ended by itself. " + ("Went over the" if cause else "Used up: the")
        print(f"{how} {over}")
        print(("The worker did not finish. " if unfinished else "") + ("What it had changed was not taken into the project. " if held.undelivered or held.conflict
              else "What it had changed is in the project. ") + f"Nothing of it is verified yet; see what works: taskrail proof --task {task['id']} --check-acceptance --strict")
        print(how_to_continue(task, over))
    return 2 if state in {"blocked", "looping", "killed"} else 0


def dollar_warning(command: str, adapter: str = "shell") -> str | None:
    """Said before the start: what the task's dollar limit cannot do for this worker, as far as its command line shows."""
    how = "turn" if adapter == "openclaw" else money.kind(command)  # the approved agent is started through TaskRail's own wrapper
    if how == "turn":
        return "note: this worker tells its cost only when its turn has ended. The dollar limit cannot stop it before; it refuses the next run."
    if how:
        return None
    return ("note: the dollar limit cannot stop this worker: its command names neither taskrail-router nor taskrail-usage-wrap. Without a cost report the rest of the "
            'limit counts as used after the run. A script that uses no model writes {"tokens": 0} to the file named by TASKRAIL_USAGE_FILE.')


def close_sessions(root: Path, task: dict[str, Any], finish=None) -> str | None:
    """End what earlier OpenClaw workers of this task may still have running. Text when that is not confirmed: then nothing may be checked or started."""
    rest, first = [], None
    for entry in task.get("execution", {}).get("open_sessions") or []:
        why = authorization.close_agent(root, task["id"], entry, boundary.child_env("worker"))
        if entry.get("isolated") and not why:  # its sandbox lives on after the session: take the files out and delete it, or only delete it when that run is lost
            why = finish(entry["key"]) if finish else isolation.discard(root, entry, boundary.child_env("worker"))
        if why:
            rest.append(entry)
            first = first or why
    if task.get("execution", {}).get("open_sessions"):
        task["execution"]["open_sessions"] = rest
        save_task(root, task)
    if rest and rest[0].get("isolated"):
        return (f"the isolated worker is not confirmed to be over ({first}). To end it yourself: openclaw sessions archive {rest[0].get('key')} ; openshell sandbox list, then delete its sandbox; "
                f"then, in your terminal: taskrail authorize --session-closed {task['id']}")
    return None if not rest else (f"OpenClaw did not confirm that the worker's session is closed ({first}). A command it left running could still change files. Is OpenClaw's gateway running? "
                     f"To end it yourself: openclaw sessions archive {rest[0].get('key')} ; then, in your terminal: taskrail authorize --session-closed {task['id']}")


def forget_sessions(root: Path, task_id: str) -> int:
    """A person says that the session is over. Never reached by an agent on MCP or a worker (boundary.require_authority)."""
    task_file_path(root, task_id)  # refuses an invalid id
    with writers.task_lock(state_path(root), task_id):
        task = read_json(task_file_path(root, task_id))
        gone = [str(e.get("key")) for e in task["execution"].get("open_sessions") or []]
        task["execution"]["open_sessions"] = []
        save_task(root, task)
        append_event(root, "sessions_declared_closed", {"task_id": task_id, "sessions": gone})
    print(f"Recorded: you say these sessions are over: {', '.join(gone)}. Checks may run again." if gone else "This task has no open session.")
    return 0


def how_to_continue(task: dict[str, Any], limit: str) -> str:
    if limit.startswith("shared"):
        return "To continue, give each worker of the run its share (taskrail-usage-wrap --max-tokens N, and --max-usd N if the task has a dollar limit), or start them one after another."
    flag = "--max-usd" if limit.startswith("dollar") else "--max-tokens"
    return f"To continue, allow more in total: taskrail budget --task {task['id']} {flag} N, then run the task again (it starts a new worker in the same files)."


def _usage_usd(usage_path: Path) -> float | None:
    """Metered USD the worker itself recorded in its usage file (taskrail-router does), else None. Never estimated here."""
    try:
        v = usagefile.load(usage_path).get("usd")
        return round(float(v), 6) if v is not None and 0 <= float(v) < float("inf") else None
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        return None


def read_usage_report(path: Path) -> tuple[int | None, str | None]:
    """(tokens, None) for a believable worker usage report, (None, why) for one that must not be counted as written."""
    return usagefile.tokens_in(path)


def classify_run_result(
    task: dict[str, Any],
    command: str,
    return_code: int | None,
    killed: bool,
    stdout: str,
    stderr: str,
    stdout_path: Path,
    stderr_path: Path,
) -> tuple[str, dict[str, Any]]:
    now = utc_now()
    produced_output = bool(stdout.strip() or stderr.strip())
    if killed:
        state = "killed"
        blocker = "max minutes reached"
        no_progress = False
    elif return_code != 0:
        state = "blocked"
        blocker = f"worker returned non-zero exit code {return_code}"
        no_progress = not produced_output
    elif produced_output:
        state = "checkpointed"
        blocker = None
        no_progress = False
    else:
        no_progress_count = int(task["execution"].get("no_progress_checkpoints", 0)) + 1
        task["execution"]["no_progress_checkpoints"] = no_progress_count
        max_no_progress = int(task["execution"]["budget"]["max_no_progress_checkpoints"])
        state = "looping" if no_progress_count >= max_no_progress else "idle"
        blocker = "no new durable state produced"
        no_progress = True

    if not no_progress:
        task["execution"]["no_progress_checkpoints"] = 0

    checkpoint = {
        "timestamp": now,
        "latest_action": f"worker command executed: {command}",
        "new_durable_state_produced": produced_output and not killed and return_code == 0,
        "artifacts_touched": [str(stdout_path), str(stderr_path)],
        "observed_blocker": blocker,
        "next_intended_action": "produce proof packet" if state == "checkpointed" else "human review or route change",
        "idle_or_looping_signal": state in {"idle", "looping"},
    }
    return state, checkpoint


@one_at_a_time
def command_proof(args: argparse.Namespace) -> int:
    root = current_root()
    if getattr(args, "proof_command", None) == "attach":
        return command_proof_attach(args)
    with writers.checking(root, state_path(root), args.locked_task):  # before the task is read: the run, its files and the proof belong together
        return _make_proof(args, root)


def _make_proof(args: argparse.Namespace, root: Path) -> int:
    task = chosen_task(root, args.locked_task)
    context_path = task_manifest_path(root, task)
    context = read_json(context_path)
    event_log = state_path(root, EVENT_LOG)
    events = read_events(root)
    last_run = task.get("execution", {}).get("last_run")
    wanted = getattr(args, "run_id", None)
    if wanted and (last_run or {}).get("id") != wanted:
        raise RunReplaced(f"task {task['id']} was run again by another command, so there is no proof for {wanted}")
    unclosed = close_sessions(root, task)
    if unclosed:
        raise SystemExit(f"No check was run: {unclosed}")
    mark = writers.before_checks(root, state_path(root), task["id"])
    acceptance_results = evaluate_acceptance_checks(root, task) if args.check_acceptance else []
    base_checks = build_proof_checks(root, task, context, event_log, last_run)
    policy = read_proof_policy(root)
    policy_result = evaluate_proof_policy(base_checks, acceptance_results, policy)
    proof_summary = build_proof_summary(root, task, context, last_run, acceptance_results)
    proof = {
        "created_at": utc_now(),
        "task_id": task["id"],
        "goal": task["goal"],
        "state": "proof_ready",
        "summary": args.summary
        or f"{sum(r.get('status') == 'pass' for r in acceptance_results)} of {len(acceptance_results)} acceptance checks passed; last worker run: {'exit code ' + str(last_run.get('return_code')) if last_run else 'none'}.",
        "checks": base_checks,
        "acceptance_checks": acceptance_results,
        "proof_summary": proof_summary,
        "usage": usagefile.summary(task.get("execution", {})),
        "cost": money.summary(task.get("execution", {})),
        "over_budget": money.overrun(task.get("execution", {})),
        "policy": policy_result,
        "artifacts": {
            "task_spec": str(task_file_path(root, task["id"])),
            "context_manifest": str(context_path),
            "event_log": str(event_log),
            "last_run": last_run,
        },
        "context": {
            "included_files": context["included_count"],
            "included_bytes": context["included_bytes"],
            "excluded_files": context["excluded_count"],
        },
        "residual_risks": [
            "Live adapters execute configured shell commands and need careful user configuration.",
            "TaskRail records approval gates but does not control external git hosting permissions.",
            "No background scheduler exists yet.",
        ],
        "approval": {
            "required_before_shared_state": True,
            "status": "pending",
        },
        "event_count": len(events),
    }
    vrec = record_verification(root, task, acceptance_results, policy, mark)
    proof["verification"] = {k: vrec[k] for k in ("status", "reasons", "contract_sha", "artifacts_digest", "record_sha", "level_required", "trust")}
    proof_path = task_artifact_path(root, PROOF_PACKET, task["id"])
    write_json(proof_path, proof)
    args.packet = proof
    mirror_active(root, task["id"], PROOF_PACKET, proof_path)
    task["updated_at"] = proof["created_at"]
    task["execution"]["state"] = "proof_ready"  # evidence generated; this is NOT verification (see task["verification"])
    task["verification"] = {"status": vrec["status"], "record_sha": vrec["record_sha"], "checked_at": vrec["created_at"]}
    save_task(root, task)
    append_event(root, "proof_packet_created", {"task_id": task["id"], "state": "proof_ready"})
    append_notification(root, "task_proof_ready", task["id"], {"proof_path": str(proof_path)})
    append_notification(root, "task_approval_waiting", task["id"], {"proof_path": str(proof_path)})
    print(f"Wrote {proof_path}")
    optional = verdict.optional_note(acceptance_results)
    print(f"Verification: {vrec['status']}" + (f", with {optional}" if optional and vrec["status"] == "verified" else "")
          + (" - " + "; ".join(vrec["reasons"]) if vrec["reasons"] else ""))
    print_overrun(task)
    print(f"Worker tokens reported: {usagefile.line(task['execution'], (task['execution'].get('budget') or {}).get('max_tokens'))}")
    if vrec["status"] == "failed":
        for reason in earlier_check_failures(root, acceptance_results):
            print(f"Failed earlier on this task, must stay fixed: {reason}")
    if args.strict and (proof_has_failures(proof) or vrec["status"] != "verified"):
        why = "; ".join(strict_problems(last_run, policy_result)) if vrec["status"] == "verified" else ""
        raise SystemExit("Proof created, but strict verification did not pass" + (f": the checks pass, but {why}." if why else "."))
    return 0


def strict_problems(last_run: dict[str, Any] | None, policy_result: dict[str, Any]) -> list[str]:
    """What `proof --strict` and `approve` ask for beyond the acceptance checks, and is missing."""
    out = []
    if last_run and last_run.get("return_code") != 0:
        code = last_run.get("return_code")
        out.append("the last worker " + (f"ended with exit code {code}" if code is not None else "was stopped at its time limit"))
    return out + [f for f in policy_result.get("failures", []) if not (out and f.startswith("1 base "))]


def record_verification(root: Path, task: dict[str, Any], acceptance_results: list[dict[str, Any]], policy: dict[str, Any], mark: str | None = None) -> dict[str, Any]:
    """Judge the results against the FROZEN contract (not against whatever the task file says now) and store the record."""
    state = state_path(root)
    if not verify.latest_contract(state, task["id"]):
        verify.freeze_contract(state, task, reason="frozen at first proof (task predates contracts)")
    contract = verify.latest_contract(state, task["id"])
    problems = verify.contract_problems(state, task)
    art, scope, unbound = verify.bound_artifacts(root, contract)  # after the checks ran: what they wrote is part of the bound state
    claim = verify.load_stop_claim(state, task["id"])
    stop = None
    if claim:
        decl = {c["id"]: c for c in contract.get("stop_conditions", [])}
        chk = (decl.get(claim.get("condition")) or {}).get("check")
        res = evaluate_acceptance_checks(root, {"id": task["id"], "acceptance_checks": [chk]}) if chk else []
        stop = {"claim": claim, "check_status": (res[0].get("status") if res else None)}
    foreign = writers.foreign_changes(root, state, task["id"], mark)
    rec = verify.evaluate(contract, acceptance_results, art, verify.attestations(state, task["id"]), problems, policy, stop, (scope, "; ".join(filter(None, (unbound, foreign))) or None))
    if foreign:
        rec["foreign_changes"] = foreign  # kept in the record: a later look at it must not count as verified either
    rec = verify.save_verification(state, rec)
    if rec["status"] == "verified":
        writers.credited(state, task["id"], art)
    return rec


def build_proof_summary(
    root: Path,
    task: dict[str, Any],
    context: dict[str, Any],
    last_run: dict[str, Any] | None,
    acceptance_results: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "changed_files": summarize_changed_files(root),
        "diff": summarize_git_diff(root),
        "artifacts": summarize_proof_artifacts(root, task, context, last_run),
        "acceptance": summarize_acceptance_results(acceptance_results),
        "media": summarize_media_evidence([]),
    }


def summarize_changed_files(root: Path) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            ["git", "status", "--short"],
            cwd=root,
            env=boundary.child_env("check", scrub_secrets=True),  # the worker can write this repository's git configuration
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "available": False,
            "source": "git status --short",
            "total": 0,
            "files": [],
            "truncated": 0,
            "reason": str(exc),
        }
    if completed.returncode != 0:
        return {
            "available": False,
            "source": "git status --short",
            "total": 0,
            "files": [],
            "truncated": 0,
            "reason": (completed.stderr or completed.stdout or "git status failed").strip(),
        }

    files: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines():
        if not line.strip():
            continue
        status = line[:2].strip() or line[:2]
        path = line[3:].strip() if len(line) > 3 else ""
        if path.startswith(f"{STATE_DIR}/") or path == STATE_DIR:
            continue
        files.append({"status": status, "path": path})
    preview = files[:20]
    return {
        "available": True,
        "source": "git status --short",
        "total": len(files),
        "files": preview,
        "truncated": max(len(files) - len(preview), 0),
    }


def summarize_git_diff(root: Path) -> dict[str, Any]:
    stat = run_git_summary(root, ["git", "diff", "--stat", "--no-color"])
    names = run_git_summary(root, ["git", "diff", "--name-only"])
    if not stat["available"] or not names["available"]:
        return {
            "available": False,
            "source": "git diff",
            "stat": "",
            "files": [],
            "total_files": 0,
            "truncated": 0,
            "reason": stat.get("reason") or names.get("reason"),
        }
    files = [
        line.strip()
        for line in names["stdout"].splitlines()
        if line.strip() and not line.strip().startswith(f"{STATE_DIR}/")
    ]
    preview = files[:20]
    return {
        "available": True,
        "source": "git diff",
        "stat": stat["stdout"].strip(),
        "files": preview,
        "total_files": len(files),
        "truncated": max(len(files) - len(preview), 0),
    }


def run_git_summary(root: Path, command: list[str]) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            command,
            cwd=root,
            env=boundary.child_env("check", scrub_secrets=True),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "stdout": "", "reason": str(exc)}
    if completed.returncode != 0:
        return {
            "available": False,
            "stdout": "",
            "reason": (completed.stderr or completed.stdout or f"{' '.join(command)} failed").strip(),
        }
    return {"available": True, "stdout": completed.stdout or "", "reason": None}


def summarize_proof_artifacts(
    root: Path,
    task: dict[str, Any],
    context: dict[str, Any],
    last_run: dict[str, Any] | None,
) -> dict[str, Any]:
    artifact_dir = task_artifact_dir(root, task["id"])
    paths: list[dict[str, Any]] = [
        {"name": "task_spec", "path": str(task_file_path(root, task["id"])), "exists": task_file_path(root, task["id"]).exists()},
        {"name": "context_manifest", "path": str(task_artifact_path(root, CONTEXT_MANIFEST, task["id"])), "exists": task_artifact_path(root, CONTEXT_MANIFEST, task["id"]).exists()},
        {"name": "event_log", "path": str(state_path(root, EVENT_LOG)), "exists": state_path(root, EVENT_LOG).exists()},
        {"name": "task_artifact_dir", "path": str(artifact_dir), "exists": artifact_dir.exists()},
    ]
    if last_run:
        for name in ("meta_path", "stdout_path", "stderr_path"):
            path_value = last_run.get(name)
            if path_value:
                paths.append({"name": name, "path": path_value, "exists": Path(path_value).exists()})
    return {
        "count": len(paths),
        "paths": paths,
        "last_run": {
            "adapter": last_run.get("adapter") if last_run else None,
            "return_code": last_run.get("return_code") if last_run else None,
            "state": task.get("execution", {}).get("state"),
        },
        "context": {
            "included_files": context.get("included_count"),
            "included_bytes": context.get("included_bytes"),
            "excluded_files": context.get("excluded_count"),
        },
    }


def summarize_acceptance_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {"pass": 0, "fail": 0, "pending": 0, "other": 0}
    items: list[dict[str, Any]] = []
    for result in results:
        status = result.get("status")
        if status in counts:
            counts[status] += 1
        else:
            counts["other"] += 1
        items.append(
            {
                "name": result.get("name"),
                "type": result.get("type"),
                "status": status,
                "return_code": result.get("return_code"),
                "stdout_path": result.get("stdout_path"),
                "stderr_path": result.get("stderr_path"),
            }
        )
    return {
        "total": len(results),
        "passed": counts["pass"],
        "failed": counts["fail"],
        "pending": counts["pending"],
        "other": counts["other"],
        "items": items,
    }


def summarize_media_evidence(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "total": len(items),
        "screenshots": len([item for item in items if item.get("type") == "screenshot"]),
        "items": items[:20],
        "truncated": max(len(items) - 20, 0),
    }


def command_proof_attach(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    task = chosen_task(root, args.locked_task)
    proof_path = task_artifact_path(root, PROOF_PACKET, task["id"])
    if not proof_path.exists():
        raise SystemExit(f"Cannot attach evidence. Missing proof packet: {proof_path}")
    if not args.screenshot:
        raise SystemExit("proof attach requires --screenshot <path>")
    screenshot_path = Path(args.screenshot)
    if not screenshot_path.is_absolute():
        screenshot_path = root / screenshot_path
    if not screenshot_path.exists():
        raise SystemExit(f"Screenshot path does not exist: {screenshot_path}")
    if not screenshot_path.is_file():
        raise SystemExit(f"Screenshot path is not a file: {screenshot_path}")

    proof = read_json(proof_path)
    evidence = proof.setdefault("media_evidence", [])
    item = {
        "type": "screenshot",
        "path": str(screenshot_path),
        "filename": screenshot_path.name,
        "suffix": screenshot_path.suffix,
        "size_bytes": screenshot_path.stat().st_size,
        "label": args.label or screenshot_path.stem,
        "note": args.note,
        "attached_at": utc_now(),
        "copied": False,
    }
    evidence.append(item)
    proof.setdefault("proof_summary", {})["media"] = summarize_media_evidence(evidence)
    proof["updated_at"] = item["attached_at"]
    write_json(proof_path, proof)
    mirror_active(root, task["id"], PROOF_PACKET, proof_path)
    append_event(root, "proof_media_attached", {"task_id": task["id"], "path": str(screenshot_path), "type": "screenshot"})
    append_notification(root, "proof_media_attached", task["id"], {"path": str(screenshot_path), "type": "screenshot"})
    payload = {"task_id": task["id"], "proof_path": str(proof_path), "media": item, "media_count": len(evidence)}
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"Attached screenshot evidence to task {task['id']}: {screenshot_path}")
    return 0


def read_proof_policy(root: Path) -> dict[str, Any]:
    data = read_json_optional(state_path(root, POLICY_FILE), {"proof": DEFAULT_PROOF_POLICY})
    policy = dict(DEFAULT_PROOF_POLICY)
    policy.update(data.get("proof", {}))
    return policy


def evaluate_proof_policy(
    checks: list[dict[str, Any]],
    acceptance_checks: list[dict[str, Any]],
    policy: dict[str, Any],
) -> dict[str, Any]:
    failures: list[str] = []
    failed_base = [check for check in checks if check.get("status") != "pass"]
    if failed_base:
        failures.append(f"{len(failed_base)} base proof check(s) failed")

    passed_acceptance = [check for check in acceptance_checks if check.get("status") == "pass"]
    pending_manual = [
        check
        for check in acceptance_checks
        if check.get("type") == "manual" and check.get("status") == "pending"
    ]
    # an optional check informs; it blocks nothing (docs/VERIFICATION.md). A check without the mark counts as required
    failed_acceptance = [check for check in acceptance_checks if check.get("status") == "fail" and check.get("mandatory", True)]
    failures += verdict.policy_shortfall(acceptance_checks, policy)
    if failed_acceptance:
        failures.append(f"{len(failed_acceptance)} acceptance check(s) failed")

    return {
        "status": "pass" if not failures else "fail",
        "config": policy,
        "observed": {
            "base_failures": len(failed_base),
            "acceptance_passes": len(passed_acceptance),
            "acceptance_failures": sum(check.get("status") == "fail" for check in acceptance_checks),  # all of them, as always
            "required_acceptance_failures": len(failed_acceptance),
            "pending_manual_checks": len(pending_manual),
        },
        "failures": failures,
    }


def build_proof_checks(
    root: Path,
    task: dict[str, Any],
    context: dict[str, Any],
    event_log: Path,
    last_run: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = [
        {
            "name": "task_spec_exists",
            "status": "pass",
            "path": str(task_file_path(root, task["id"])),
        },
        {
            "name": "context_manifest_exists",
            "status": "pass",
            "path": str(task_manifest_path(root, task)),
            "included_files": context.get("included_count"),
        },
        {
            "name": "event_log_exists",
            "status": "pass" if event_log.exists() else "fail",
            "path": str(event_log),
        },
        {
            "name": "checkpoint_state_present",
            "status": "pass" if task.get("execution", {}).get("last_checkpoint") else "fail",
            "state": task.get("execution", {}).get("state"),
        },
    ]
    if last_run:
        checks.append(
            {
                "name": "worker_return_code_zero",
                "status": "pass" if last_run.get("return_code") == 0 else "fail",
                "return_code": last_run.get("return_code"),
                "stdout_path": last_run.get("stdout_path"),
                "stderr_path": last_run.get("stderr_path"),
            }
        )
    return checks


def evaluate_acceptance_checks(root: Path, task: dict[str, Any]) -> list[dict[str, Any]]:
    checks = task.get("acceptance_checks") or []
    results = _run_acceptance_checks(root, task, checks)
    for check, result in zip(checks, results):  # one result per check, in order
        result["mandatory"] = check.get("mandatory", True) is not False if isinstance(check, dict) else True
    return results


def _run_acceptance_checks(root: Path, task: dict[str, Any], checks: list[Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for index, check in enumerate(checks, start=1):
        if isinstance(check, str):
            check = parse_acceptance_check(check)
        check_type = check.get("type", "manual")
        if check_type == "profile":
            results.append(profiles.run(root, check))
            continue
        if check_type == "isolation":
            results.append(isolation.judge(root, task, check))
            continue
        if check_type != "command":
            results.append(
                {
                    "name": check.get("name") or f"acceptance_{index}",
                    "type": check_type,
                    "status": "pending",
                    "description": check.get("description") or check.get("name"),
                }
            )
            continue
        results.append(run_acceptance_command(root, check, index, task.get("id")))
    append_event(root, "acceptance_checks_evaluated", {"count": len(results)})
    return results


def earlier_check_failures(root: Path, results: list[dict[str, Any]], limit: int = 5) -> list[str]:
    """Distinct reasons for which earlier attempts at this task failed. For the next worker's instructions only: no verdict uses them."""
    current = {str(r.get("reason")) for r in results}
    seen: list[str] = []
    for path in sorted((task_artifact_dir(root) / ARTIFACTS_DIR).glob("check-*/check.json"), key=lambda p: p.parent.name.rsplit("-", 1)[-1]):
        try:
            reason = json.loads(path.read_text(encoding="utf-8")).get("reason")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(reason, str) and reason not in current and reason not in seen:
            seen.append(reason)
    return [" ".join(r.split())[-300:] for r in seen[-limit:]]


def run_acceptance_command(root: Path, check: dict[str, Any], index: int, task_id: str | None = None) -> dict[str, Any]:
    command = check.get("command")
    if not command:
        return {
            "name": check.get("name") or f"acceptance_{index}",
            "type": "command",
            "status": "fail",
            "reason": "missing command",
        }
    try:
        hold = authorization.require_check(root, command, task_id or active_task_id(root))
    except authorization.Refused as exc:  # the other checks still run; without this one the result is never "verified"
        return {"name": check.get("name") or f"acceptance_{index}", "type": "command", "command": command, "status": "not_run", "reason": str(exc)}
    run_id = f"check-{index}-{time.time_ns()}"
    task_id = task_id or active_task_id(root)
    artifact_dir = task_artifact_dir(root, task_id) / ARTIFACTS_DIR / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = artifact_dir / "stdout.txt"
    stderr_path = artifact_dir / "stderr.txt"
    started_at = utc_now()
    # real test suites take minutes; a check may set its own timeout_seconds
    check_timeout = float(check.get("timeout_seconds") or DEFAULT_CHECK_TIMEOUT_SECONDS)
    from .shell import check_shell, run_check
    shell_used = check_shell()[1]
    try:
        completed, shell_used = run_check(command, cwd=root, timeout=check_timeout)
        return_code = completed.returncode
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        return_code = None
        stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
        stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode(errors="replace")
        timed_out = True
    finally:
        if hold:
            hold.release()
    stdout_path.write_text(stdout, encoding="utf-8")
    stderr_path.write_text(stderr, encoding="utf-8")
    low = stderr.lower()
    unavailable = return_code is not None and return_code != 0 and (
        return_code == 127 or "is not recognized as an internal or external command" in low or "command not found" in low)
    result = {
        "name": check.get("name") or f"acceptance_{index}",
        "type": "command",
        "command": command,
        # a verifier that cannot run is missing evidence, not a verdict on the work: never a pass, reported as inconclusive
        "status": "error" if unavailable else ("pass" if return_code == 0 and not timed_out else "fail"),
        **({"reason": "verifier unavailable: the check command could not be started"} if unavailable else {}),
        **({"reason": checkoutput.reason(command, return_code, stdout, stderr, root)} if (not unavailable and (timed_out or return_code != 0)) else {}),
        "return_code": return_code,
        "timed_out": timed_out,
        "shell": shell_used,
        "started_at": started_at,
        "finished_at": utc_now(),
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
    }
    write_json(artifact_dir / "check.json", result)
    mirror_active(root, task_id, f"{ARTIFACTS_DIR}/{run_id}", artifact_dir)
    return result


def proof_has_failures(proof: dict[str, Any]) -> bool:
    base_failed = any(check.get("status") != "pass" for check in proof.get("checks", []))
    acceptance_failed = any(check.get("status") == "fail" and check.get("mandatory", True) for check in proof.get("acceptance_checks", []))
    policy_failed = proof.get("policy", {}).get("status", "pass") == "fail"
    return base_failed or acceptance_failed or policy_failed


@one_at_a_time
def command_approve(args: argparse.Namespace) -> int:
    boundary.require_authority("taskrail approve")
    root = current_root()
    ensure_initialized(root)
    task_id = args.locked_task
    task_path = task_file_path(root, task_id)
    if not task_path.exists():
        raise SystemExit(f"Unknown task id: {task_id}")
    task = read_json(task_path)
    policy = read_proof_policy(root)
    vstate = verify.current_state(state_path(root), root, task, policy)
    if vstate["status"] == "stopped":
        raise SystemExit(f"Cannot approve task {task_id}: the worker stopped correctly and the objective is not met. "
                         "Resolve the stop (amend the contract with the missing authorization or decision, re-run) or close the task; an approval would imply completion.")
    proof_path = task_artifact_path(root, PROOF_PACKET, task_id)
    if not proof_path.exists():
        raise SystemExit(f"Cannot approve task {task_id}. Missing proof packet: {proof_path}")
    proof = read_json(proof_path)
    if proof.get("task_id") != task_id:
        raise SystemExit(f"Cannot approve task {task_id}: its proof packet names a different task ({proof.get('task_id')!r}). Run `taskrail proof` again.")
    review = build_review_payload(root, proof, task)
    if review["checks"]["blocking"]:
        raise SystemExit(f"Cannot approve task {task_id}. Proof has {review['checks']['blocking']} failing check(s): "
                         + "; ".join(f"{f['name']} ({' '.join(str(f.get('reason') or f['status']).split())[:200]})" for f in [f for f in review["failures"] if f["mandatory"]][:4]) + ".")
    authored = _checks_authored_note(task)
    if authored:
        print(authored, file=sys.stderr)
    if vstate["status"] == "failed":
        raise SystemExit(f"Cannot approve task {task_id}. Verification failed: {'; '.join(vstate['reasons'][:3])}")
    unverified = vstate["status"] != "verified" or not vstate["fresh"]
    if unverified:
        if not getattr(args, "accept_unverified", False):
            raise SystemExit(f"Cannot approve task {task_id}: verification is {vstate['status']}{'' if vstate['fresh'] else ' (stale)'}: "
                             f"{'; '.join(vstate['reasons'][:3]) or 'nothing was verified'}. Run `taskrail verify`, or record an explicit human decision "
                             f"with --accept-unverified --note \"why\".")
        if not (args.note or "").strip():
            raise SystemExit("--accept-unverified needs --note explaining why the work is accepted without verified evidence.")
    # The approval is an authority record of its own (hashed, signed and sealed like a verification record); the copies
    # in the proof packet and the task file are for display. `taskrail gate` decides from the record alone.
    record = verify.record_approval(state_path(root), root, task, policy, args.by, args.note, unverified, expected_id=task_id)
    now = record["approved_at"]
    proof["approval"] = record
    task["approval"]["binding"] = record["binding"]
    task["approval"]["accepted_unverified"] = unverified
    task["approval"]["approval_sha"] = record["approval_sha"]
    task["approval"]["status"] = "approved"
    task["approval"]["approved_at"] = now
    task["approval"]["approved_by"] = args.by
    task["execution"]["state"] = "approved"
    task["updated_at"] = now
    write_json(proof_path, proof)
    write_json(task_path, task)
    mirror_active(root, task_id, PROOF_PACKET, proof_path)
    mirror_active(root, task_id, TASK_SPEC, data=task)
    append_event(root, "approved", {"task_id": task["id"], "approved_by": args.by})
    append_notification(root, "task_approved", task["id"], {"approved_by": args.by})
    uncovered = verify.uncovered_dirs(root) if (record.get("binding") or {}).get("binding_scope") == "workspace" else []
    payload = {
        "not_covered": uncovered,
        "task_id": task["id"],
        "approval": proof["approval"],
        "proof_path": str(proof_path),
        "active_task_id": active_task_id(root),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"Approved task {task['id']}. Trust: {record['trust']}"
              + (" (unsigned: anyone who can write .taskrail/ can forge or alter this approval; see docs/TRUST_BOUNDARY.md)." if record["trust"] == "local-unsealed" else "."))
        if not record.get("hmac"):
            print("Unsigned approval: fine for local work, but it gives no authority to publish. `taskrail gate publish` and `gate submit` "
                  "need an approval made with a signing key (TASKRAIL_SEAL_KEY_FILE).")
        if uncovered:
            print("Not covered by this approval (later changes there are not noticed): " + ", ".join(uncovered)
                  + ". Declare what matters with --deliverable; see docs/TRUST_BOUNDARY.md.")
    return 0


@one_at_a_time
def command_reject(args: argparse.Namespace) -> int:
    boundary.require_authority("taskrail reject")  # withdrawing an approval is the human's decision, like making one
    root = current_root()
    ensure_initialized(root)
    task_id = args.locked_task
    task_path = task_file_path(root, task_id)
    if not task_path.exists():
        raise SystemExit(f"Unknown task id: {task_id}")
    task = read_json(task_path)
    proof_path = task_artifact_path(root, PROOF_PACKET, task_id)
    if not proof_path.exists():
        raise SystemExit(f"Cannot reject task {task_id}. Missing proof packet: {proof_path}")
    proof = read_json(proof_path)
    now = utc_now()
    verify.withdraw_approval(state_path(root), task_id, "rejected", args.by, args.note)
    proof["approval"] = {
        "required_before_shared_state": True,
        "status": "rejected",
        "rejected_at": now,
        "rejected_by": args.by,
        "note": args.note,
    }
    task["approval"]["status"] = "rejected"
    task["approval"]["rejected_at"] = now
    task["approval"]["rejected_by"] = args.by
    task["approval"]["note"] = args.note
    task["execution"]["state"] = "rejected"
    task["updated_at"] = now
    write_json(proof_path, proof)
    write_json(task_path, task)
    mirror_active(root, task_id, PROOF_PACKET, proof_path)
    mirror_active(root, task_id, TASK_SPEC, data=task)
    append_event(root, "rejected", {"task_id": task["id"], "rejected_by": args.by})
    append_notification(root, "task_rejected", task["id"], {"rejected_by": args.by, "note": args.note})
    payload = {
        "task_id": task["id"],
        "approval": proof["approval"],
        "proof_path": str(proof_path),
        "active_task_id": active_task_id(root),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"Rejected task {task['id']}.")
    return 0


@one_at_a_time
def command_revise(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    task_id = args.locked_task
    task_path = task_file_path(root, task_id)
    if not task_path.exists():
        raise SystemExit(f"Unknown task id: {task_id}")
    task = read_json(task_path)
    proof_path = task_artifact_path(root, PROOF_PACKET, task_id)
    if not proof_path.exists():
        raise SystemExit(f"Cannot request revision for task {task_id}. Missing proof packet: {proof_path}")
    proof = read_json(proof_path)
    now = utc_now()
    verify.withdraw_approval(state_path(root), task_id, "revision_requested", args.by, args.note)
    proof["approval"] = {
        "required_before_shared_state": True,
        "status": "revision_requested",
        "revision_requested_at": now,
        "revision_requested_by": args.by,
        "note": args.note,
    }
    task["approval"]["status"] = "revision_requested"
    task["approval"]["revision_requested_at"] = now
    task["approval"]["revision_requested_by"] = args.by
    task["approval"]["note"] = args.note
    task["execution"]["state"] = "revision_requested"
    task["updated_at"] = now
    write_json(proof_path, proof)
    write_json(task_path, task)
    mirror_active(root, task_id, PROOF_PACKET, proof_path)
    mirror_active(root, task_id, TASK_SPEC, data=task)
    append_event(root, "revision_requested", {"task_id": task["id"], "revision_requested_by": args.by})
    append_notification(root, "task_revision_requested", task["id"], {"revision_requested_by": args.by, "note": args.note})
    payload = {
        "task_id": task["id"],
        "approval": proof["approval"],
        "proof_path": str(proof_path),
        "active_task_id": active_task_id(root),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"Revision requested for task {task['id']}.")
    return 0


def status_verification(task: dict[str, Any], proof: dict[str, Any]) -> str:
    """The proof's verdict, or that there is none yet for the latest run (a verdict on older work must not be read as current)."""
    if not proof:
        return "none (no proof yet)"
    if task.get("execution", {}).get("state") in {"running", "checkpointed", "interrupted"}:
        return "none for the latest run (create a new proof)"
    return str((proof.get("verification") or {}).get("status") or "unknown")


def command_status(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    task = read_json_optional(task_file_path(root, active_task_id(root)))
    if task.get("id"):
        task = recover_interrupted(root, task)
    context = read_json_optional(active_or_legacy_artifact_path(root, CONTEXT_MANIFEST))
    proof = read_json_optional(active_or_legacy_artifact_path(root, PROOF_PACKET))
    events = read_events(root)
    status = {
        "project": read_json_optional(state_path(root, "state.json")).get("name", root.name),
        "active_task_id": task.get("id"),
        "task_id": task.get("id"),
        "goal": task.get("goal"),
        "state": task.get("execution", {}).get("state", "missing_task"),
        "approval": task.get("approval", {}).get("status") or proof.get("approval", {}).get("status"),
        "context_included_files": context.get("included_count"),
        "proof_exists": bool(proof),
        "verification": status_verification(task, proof),
        "last_run": task.get("execution", {}).get("last_run"),
        "event_count": len(events),
        "tokens_used": int(task.get("execution", {}).get("tokens_used", 0) or 0),
        "max_tokens": (task.get("execution", {}).get("budget") or {}).get("max_tokens"),
        "unreported_runs": int(task.get("execution", {}).get("unreported_runs", 0) or 0),
        "usage": usagefile.summary(task.get("execution", {})),
        "cost": money.summary(task.get("execution", {})),
        "over_budget": money.overrun(task.get("execution", {})),
    }
    status["verdict"], status["next_step"] = verdict.of(state_path(root), root, task, read_proof_policy(root)) if task.get("id") else ("no task", 'taskrail new "<goal>"')
    if status["verification"] == "verified" and not status["verdict"].startswith("verified"):
        now = verify.current_state(state_path(root), root, task, read_proof_policy(root))
        if not status["verdict"].startswith(("rejected", "revision requested")) or not now["fresh"] or now["status"] != "verified":  # a person may refuse work that is verified
            status["verification"] = "out of date (an earlier verification that does not count now; see the verdict)"
    if args.json:
        print(json.dumps(status, indent=2, sort_keys=True))
    else:
        print(f"project: {status['project']}")
        print(f"task: {status['task_id'] or '-'}")
        print(f"state: {status['state']}")
        print(f"approval: {status['approval'] or '-'}")
        print(f"context files: {status['context_included_files'] if status['context_included_files'] is not None else '-'}")
        print(f"proof exists: {str(status['proof_exists']).lower()}")
        print(f"verification: {status['verification']}")
        print_overrun(task)
        print(f"events: {status['event_count']}")
        if status["task_id"]:
            print(f"worker tokens reported: {usagefile.line(task.get('execution', {}), status['max_tokens'])}")
            if status["cost"]["limit_usd"] is not None or status["cost"]["usd"] is not None:
                print(f"worker cost: {money.line(task.get('execution', {}))}")
        print(f"verdict: {status['verdict']}")
        print(f"next: {status['next_step']}")
    return 0


def build_review_payload(root: Path, proof: dict[str, Any], task: dict[str, Any]) -> dict[str, Any]:
    checks = proof.get("checks", [])
    acceptance_checks = proof.get("acceptance_checks", [])
    all_checks = checks + acceptance_checks
    failed = [check for check in all_checks if check.get("status") not in {"pass"}]
    optional = verdict.optional_failures(acceptance_checks)
    pending = [check for check in all_checks if check.get("status") == "pending"]
    policy = proof.get("policy", {"status": "unknown"})
    if policy.get("status") == "fail":
        failed.append({"name": "proof_policy", "status": "fail", "reason": "; ".join(policy.get("failures", []))})
    return {
        "task_id": proof.get("task_id"),
        "goal": proof.get("goal"),
        "state": task.get("execution", {}).get("state") or proof.get("state"),
        "approval": proof.get("approval", {}).get("status"),
        "checks": {
            "total": len(all_checks) + (1 if policy.get("status") in {"pass", "fail"} else 0),
            "failed": len(failed),
            "blocking": sum(bool(check.get("mandatory", True)) for check in failed),  # what stops an approval
            "pending": len(pending),
            "optional_failed": len(optional),
        },
        "optional_failures": summarize_failed_checks(optional),
        "policy": policy,
        "last_run": proof.get("artifacts", {}).get("last_run"),
        "usage": proof.get("usage"),
        "proof_summary": proof.get("proof_summary", {}),
        "failures": summarize_failed_checks(failed),
    }


def queue_snapshot_preview(root: Path) -> dict[str, Any]:
    policy = read_proof_policy(root)
    rows = [task_queue_row(root, task, policy) for task in list_tasks(root)]
    groups = {
        "runnable": [row for row in rows if row["queue_state"] == "runnable"],
        "blocked": [row for row in rows if row["queue_state"] == "blocked"],
        "approval_waiting": [row for row in rows if row["queue_state"] == "approval_waiting"],
        "completed": [row for row in rows if row["queue_state"] == "completed"],
    }
    return {
        "policy": {"dependency_gate": policy.get("dependency_gate", "verified")},
        "counts": {name: len(group) for name, group in groups.items()},
        "groups": groups,
    }


def dashboard_next_action(task: dict[str, Any], proof: dict[str, Any], review: dict[str, Any] | None, queue: dict[str, Any]) -> str:
    task_state = task.get("execution", {}).get("state", "missing_task")
    approval = task.get("approval", {}).get("status") or proof.get("approval", {}).get("status")
    if not task:
        return "Create a task with: taskrail new \"<goal>\""
    if not proof:
        if task_state == "draft":
            return "Run the worker: taskrail run --adapter shell --command \"your worker\""
        return "Produce proof with: taskrail proof --check-acceptance --strict"
    if review and review["checks"]["blocking"]:
        return "Fix failing proof checks before approval."
    if approval == "revision_requested":
        return "Run the requested revision, then produce a fresh proof packet."
    if approval != "approved":
        return "Review proof, then approve or revise."
    if queue["counts"].get("runnable", 0):
        return "Approved. Continue with next runnable queue task or gate shared-state action."
    return "Approved. Gate merge, publish, or submit when ready."


def build_dashboard(root: Path) -> dict[str, Any]:
    task = read_json_optional(task_file_path(root, active_task_id(root)))
    context = read_json_optional(active_or_legacy_artifact_path(root, CONTEXT_MANIFEST))
    proof = read_json_optional(active_or_legacy_artifact_path(root, PROOF_PACKET))
    events = read_events(root)
    queue = queue_snapshot_preview(root)
    review = build_review_payload(root, proof, task) if proof else None
    return {
        "project": read_json_optional(state_path(root, "state.json")).get("name", root.name),
        "active_task": {
            "id": task.get("id"),
            "goal": task.get("goal"),
            "state": task.get("execution", {}).get("state", "missing_task"),
            "approval": task.get("approval", {}).get("status") or proof.get("approval", {}).get("status"),
            "worker_role": task.get("worker_role"),
            "model_route": task.get("execution", {}).get("model_route"),
            "budget": task.get("execution", {}).get("budget", {}),
        },
        "context": {
            "available": bool(context),
            "included_files": context.get("included_count"),
            "path": str(active_or_legacy_artifact_path(root, CONTEXT_MANIFEST)) if context else None,
        },
        "queue": {
            "counts": queue["counts"],
            "next_runnable": queue["groups"]["runnable"][0] if queue["groups"]["runnable"] else None,
            "approval_waiting": queue["groups"]["approval_waiting"][:3],
            "blocked": queue["groups"]["blocked"][:3],
        },
        "proof": {
            "exists": bool(proof),
            "review": review,
        },
        "events": {
            "count": len(events),
            "latest": events[-1] if events else None,
        },
        "next_action": dashboard_next_action(task, proof, review, queue),
    }


def print_dashboard(dashboard: dict[str, Any]) -> None:
    task = dashboard["active_task"]
    queue = dashboard["queue"]
    proof = dashboard["proof"]
    review = proof["review"]
    print(f"project: {dashboard['project']}")
    print(f"task: {task['id'] or '-'}")
    print(f"goal: {task['goal'] or '-'}")
    print(f"state: {task['state']}")
    print(f"approval: {task['approval'] or '-'}")
    print(f"worker_role: {task['worker_role'] or '-'}")
    print(f"model_route: {task['model_route'] or '-'}")
    budget = task.get("budget") or {}
    print(
        "budget: "
        f"tokens={budget.get('max_tokens', '-')} "
        f"minutes={budget.get('max_minutes', '-')} "
        f"no_progress={budget.get('max_no_progress_checkpoints', '-')}"
    )
    context = dashboard["context"]
    print(f"context: {'ready' if context['available'] else 'missing'} files={context['included_files'] if context['included_files'] is not None else '-'}")
    counts = queue["counts"]
    print(
        "queue: "
        f"runnable={counts['runnable']} "
        f"blocked={counts['blocked']} "
        f"approval_waiting={counts['approval_waiting']} "
        f"completed={counts['completed']}"
    )
    if queue["next_runnable"]:
        print(f"next_runnable: {queue['next_runnable']['id']} {queue['next_runnable']['goal']}")
    print(f"proof: {'ready' if proof['exists'] else 'missing'}")
    if review:
        print(f"proof_policy: {review['policy'].get('status')}")
        print(
            "proof_checks: "
            f"{review['checks']['total']} total, "
            f"{review['checks']['failed']} failed, "
            f"{review['checks']['pending']} pending"
        )
    print(f"events: {dashboard['events']['count']}")
    latest = dashboard["events"]["latest"]
    if latest:
        print(f"latest_event: {latest.get('event')} at {latest.get('timestamp')}")
    print(f"next_action: {dashboard['next_action']}")


def command_dashboard(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    dashboard = build_dashboard(root)
    if args.json:
        print(json.dumps(dashboard, indent=2, sort_keys=True))
    else:
        print_dashboard(dashboard)
    return 0


def summarize_excluded_context(context: dict[str, Any]) -> dict[str, Any]:
    reasons: dict[str, int] = {}
    for row in context.get("excluded", []):
        reason = row.get("reason") or "excluded"
        reasons[reason] = reasons.get(reason, 0) + 1
    return {
        "total": context.get("excluded_count"),
        "shown": len(context.get("excluded", [])),
        "truncated": context.get("excluded_truncated", 0),
        "reasons": reasons,
    }


def proof_artifact_paths(proof: dict[str, Any], proof_path: Path) -> dict[str, Any]:
    last_run = proof.get("artifacts", {}).get("last_run") or {}
    return {
        "proof_path": str(proof_path),
        "run_meta_path": last_run.get("meta_path"),
        "stdout_path": last_run.get("stdout_path"),
        "stderr_path": last_run.get("stderr_path"),
    }


def inspect_artifact_path(root: Path, name: str, task_id: str | None = None) -> Path:
    if task_id:
        return task_artifact_path(root, name, task_id)
    return active_or_legacy_artifact_path(root, name)


def build_inspect_packet(root: Path, task_id: str | None = None) -> dict[str, Any]:
    task_path = task_file_path(root, task_id) if task_id else task_file_path(root)
    if not task_path.exists():
        raise SystemExit(f"Unknown task id: {task_id}")
    context_path = inspect_artifact_path(root, CONTEXT_MANIFEST, task_id)
    proof_path = inspect_artifact_path(root, PROOF_PACKET, task_id)
    context = read_json(context_path)
    proof = read_json(proof_path)
    task = read_json(task_path)
    review = build_review_payload(root, proof, task)
    return {
        "task": {
            "id": task.get("id"),
            "goal": task.get("goal"),
            "state": task.get("execution", {}).get("state"),
            "approval": task.get("approval", {}).get("status") or proof.get("approval", {}).get("status"),
        },
        "context": {
            "path": str(context_path),
            "repo": context.get("repo"),
            "included_count": context.get("included_count"),
            "included_bytes": context.get("included_bytes"),
            "included_preview": context.get("included", [])[:10],
            "excluded": summarize_excluded_context(context),
        },
        "proof": {
            "path": str(proof_path),
            "policy_status": review["policy"].get("status"),
            "approval": proof.get("approval", {}).get("status"),
            "checks": review["checks"],
            "failed_checks": review["failures"],
            "summary": review["proof_summary"],
            "artifact_paths": proof_artifact_paths(proof, proof_path),
        },
    }


def print_inspect_packet(packet: dict[str, Any]) -> None:
    task = packet["task"]
    context = packet["context"]
    proof = packet["proof"]
    print(f"task: {task['id'] or '-'}")
    print(f"goal: {task['goal'] or '-'}")
    print(f"state: {task['state'] or '-'}")
    print(f"approval: {task['approval'] or '-'}")
    print(f"context: {context['path']}")
    print(f"included_files: {context['included_count'] if context['included_count'] is not None else '-'}")
    print(f"included_bytes: {context['included_bytes'] if context['included_bytes'] is not None else '-'}")
    excluded = context["excluded"]
    print(f"excluded_files: {excluded['total'] if excluded['total'] is not None else '-'} shown={excluded['shown']} truncated={excluded['truncated']}")
    if excluded["reasons"]:
        print("excluded_reasons:")
        for reason, count in sorted(excluded["reasons"].items()):
            print(f"- {reason}: {count}")
    print(f"proof: {proof['path']}")
    print(f"proof_policy: {proof['policy_status'] or '-'}")
    print(
        "proof_checks: "
        f"{proof['checks']['total']} total, "
        f"{proof['checks']['failed']} failed, "
        f"{proof['checks']['pending']} pending"
    )
    if proof["failed_checks"]:
        print("failed_checks:")
        for failure in proof["failed_checks"]:
            print(f"- {failure['name']}: {failure['status']}")
    print_proof_summary(proof.get("summary", {}))
    print("artifact_paths:")
    for name, path in proof["artifact_paths"].items():
        if path:
            print(f"- {name}: {path}")


def command_inspect(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    packet = build_inspect_packet(root, args.task_id)
    if args.json:
        print(json.dumps(packet, indent=2, sort_keys=True))
    else:
        print_inspect_packet(packet)
    return 0


def approval_queue_row(root: Path, row: dict[str, Any]) -> dict[str, Any]:
    proof_path = task_artifact_path(root, PROOF_PACKET, row["id"])
    proof = read_json_optional(proof_path)
    review = build_review_payload(root, proof, read_json(task_file_path(root, row["id"]))) if proof else None
    return {
        "task_id": row["id"],
        "goal": row["goal"],
        "state": row["state"],
        "queue_state": row["queue_state"],
        "approval": row["approval"],
        "updated_at": row["updated_at"],
        "proof_path": str(proof_path) if proof else None,
        "proof_exists": bool(proof),
        "proof_policy_status": review["policy"].get("status") if review else "missing",
        "checks": review["checks"] if review else {"total": 0, "failed": 1, "pending": 0},
        "failed_checks": review["failures"] if review else [{"name": "proof_packet", "status": "missing"}],
    }


def build_approval_queue(root: Path) -> dict[str, Any]:
    queue = queue_snapshot_preview(root)
    rows = [approval_queue_row(root, row) for row in queue["groups"]["approval_waiting"]]
    return {
        "created_at": utc_now(),
        "count": len(rows),
        "approvals": rows,
    }


def print_approval_queue(payload: dict[str, Any]) -> None:
    rows = payload["approvals"]
    if not rows:
        print("No tasks are waiting for approval.")
        return
    print(f"approval_waiting: {payload['count']}")
    for row in rows:
        checks = row["checks"]
        print(
            f"- {row['task_id']} [{row['state']}] "
            f"policy={row['proof_policy_status']} "
            f"failed={checks['failed']} "
            f"approval={row['approval'] or '-'} "
            f"updated={row['updated_at'] or '-'}"
        )
        print(f"  goal: {row['goal']}")
        print(f"  proof: {row['proof_path'] or '-'}")


def command_approvals(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    if args.approvals_command == "list":
        payload = build_approval_queue(root)
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print_approval_queue(payload)
        return 0

    raise SystemExit("Unknown approvals command")


def command_review(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    proof = read_json(active_or_legacy_artifact_path(root, PROOF_PACKET))
    task = read_task(root)
    review = build_review_payload(root, proof, task)
    failed = [f for f in review["failures"] if f["mandatory"]]
    policy = review["policy"]
    if args.json:
        print(json.dumps(review, indent=2, sort_keys=True))
    else:
        print(f"task: {review['task_id']}")
        print(f"goal: {review['goal']}")
        print(f"state: {review['state']}")
        print(f"approval: {review['approval']}")
        print(f"policy: {policy.get('status')}")
        print(
            "checks: "
            f"{review['checks']['total']} total, "
            f"{review['checks']['failed']} failed, "
            f"{review['checks']['pending']} pending"
        )
        last_run = review["last_run"]
        if review.get("usage"):
            print(f"worker tokens reported: {review['usage']['text']}" + (f"; {review['usage']['why']}" if review["usage"]["why"] else ""))
        if last_run:
            print(f"last run: {last_run.get('adapter')} rc={last_run.get('return_code')}")
            print(f"stdout: {last_run.get('stdout_path')}")
            print(f"stderr: {last_run.get('stderr_path')}")
        print_proof_summary(review.get("proof_summary", {}))
        if failed:
            print("failures:")
            for failure in failed:
                print(f"- {failure['name']}: {failure['status']}")
                if failure.get("stdout_path"):
                    print(f"  stdout: {failure['stdout_path']}")
                if failure.get("stderr_path"):
                    print(f"  stderr: {failure['stderr_path']}")
                if failure.get("reason"):  # a caller that cannot open files (an agent over MCP) needs it to correct the work
                    print(f"  reason: {' '.join(str(failure['reason']).split())}")
        for failure in review["optional_failures"]:
            print(f"optional check failed (does not block approval): {failure['name']}" + (f" - {' '.join(str(failure['reason']).split())[-400:]}" if failure.get("reason") else ""))
    return 1 if failed and args.strict else 0


def print_proof_summary(summary: dict[str, Any]) -> None:
    if not summary:
        return
    changed = summary.get("changed_files", {})
    diff = summary.get("diff", {})
    artifacts = summary.get("artifacts", {})
    acceptance = summary.get("acceptance", {})
    media = summary.get("media", {})
    print("proof_summary:")
    if changed.get("available") is False:
        print("- changed_files: unknown (no Git information for this folder)")
    else:
        print(
            "- changed_files: "
            f"{changed.get('total', 0)} total, "
            f"{changed.get('truncated', 0)} truncated"
        )
    for row in changed.get("files", [])[:5]:
        print(f"  - {row.get('status')}: {row.get('path')}")
    print(
        "- diff: "
        f"{diff.get('total_files', 0)} files, "
        f"{diff.get('truncated', 0)} truncated"
    )
    if diff.get("stat"):
        print(f"  stat: {diff.get('stat')}")
    print(f"- artifacts: {artifacts.get('count', 0)} paths")
    last_run = artifacts.get("last_run", {})
    if last_run and last_run.get("adapter"):
        print(
            "  last_run: "
            f"{last_run.get('adapter')} rc={last_run.get('return_code')} "
            f"state={last_run.get('state')}"
        )
    print(
        "- acceptance: "
        f"{acceptance.get('total', 0)} total, "
        f"{acceptance.get('passed', 0)} passed, "
        f"{acceptance.get('failed', 0)} failed, "
        f"{acceptance.get('pending', 0)} pending"
    )
    print(
        "- media: "
        f"{media.get('total', 0)} total, "
        f"{media.get('screenshots', 0)} screenshots"
    )
    for item in media.get("items", [])[:5]:
        print(f"  - {item.get('type')}: {item.get('path')}")


def summarize_failed_checks(checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    failures: list[dict[str, Any]] = []
    for check in checks:
        failures.append(
            {
                "name": check.get("name"),
                "status": check.get("status"),
                "return_code": check.get("return_code"),
                "stdout_path": check.get("stdout_path"),
                "stderr_path": check.get("stderr_path"),
                "reason": check.get("reason"),
                "mandatory": bool(check.get("mandatory", True)),
            }
        )
    return failures


def command_policy(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    policy_path = state_path(root, POLICY_FILE)
    data = read_json_optional(policy_path, {"proof": DEFAULT_PROOF_POLICY})
    proof_policy = dict(DEFAULT_PROOF_POLICY)
    proof_policy.update(data.get("proof", {}))

    if args.policy_command == "show":
        if args.json:
            print(json.dumps({"proof": proof_policy}, indent=2, sort_keys=True))
        else:
            print(f"required_acceptance_passes: {proof_policy['required_acceptance_passes']}")
            print(f"allow_pending_manual_checks: {str(proof_policy['allow_pending_manual_checks']).lower()}")
            print(f"allow_shell_adapter: {str(proof_policy['allow_shell_adapter']).lower()}")
            print(f"allow_live_adapter_templates: {str(proof_policy['allow_live_adapter_templates']).lower()}")
            print(f"dependency_gate: {proof_policy['dependency_gate']}")
            print(f"allow_outbound_notifications: {str(proof_policy['allow_outbound_notifications']).lower()}")
            print(f"allow_queue_dispatch: {str(proof_policy['allow_queue_dispatch']).lower()}")
        return 0

    if args.policy_command == "explain":
        proof = read_json_optional(active_or_legacy_artifact_path(root, PROOF_PACKET))
        explanation = {
            "policy": proof_policy,
            "proof_exists": bool(proof),
            "proof_policy_status": proof.get("policy", {}).get("status") if proof else None,
            "observed": proof.get("policy", {}).get("observed") if proof else None,
            "failures": proof.get("policy", {}).get("failures", []) if proof else ["proof packet missing"],
            "approval_blocked": not proof or proof.get("policy", {}).get("status") == "fail",
        }
        if args.json:
            print(json.dumps(explanation, indent=2, sort_keys=True))
        else:
            print(f"required_acceptance_passes: {proof_policy['required_acceptance_passes']}")
            print(f"allow_pending_manual_checks: {str(proof_policy['allow_pending_manual_checks']).lower()}")
            print(f"allow_shell_adapter: {str(proof_policy['allow_shell_adapter']).lower()}")
            print(f"allow_live_adapter_templates: {str(proof_policy['allow_live_adapter_templates']).lower()}")
            print(f"dependency_gate: {proof_policy['dependency_gate']}")
            print(f"allow_outbound_notifications: {str(proof_policy['allow_outbound_notifications']).lower()}")
            print(f"allow_queue_dispatch: {str(proof_policy['allow_queue_dispatch']).lower()}")
            print(f"proof exists: {str(explanation['proof_exists']).lower()}")
            print(f"proof policy status: {explanation['proof_policy_status'] or '-'}")
            if explanation["failures"]:
                print("blocking reasons:")
                for failure in explanation["failures"]:
                    print(f"- {failure}")
            else:
                print("blocking reasons: none")
        return 0

    if args.policy_command == "set":
        if args.required_acceptance_passes is not None:
            proof_policy["required_acceptance_passes"] = args.required_acceptance_passes
        if args.allow_pending_manual_checks is not None:
            proof_policy["allow_pending_manual_checks"] = args.allow_pending_manual_checks
        if args.allow_shell_adapter is not None:
            proof_policy["allow_shell_adapter"] = args.allow_shell_adapter
        if args.allow_live_adapter_templates is not None:
            proof_policy["allow_live_adapter_templates"] = args.allow_live_adapter_templates
        if args.dependency_gate is not None:
            proof_policy["dependency_gate"] = args.dependency_gate
        if args.allow_outbound_notifications is not None:
            proof_policy["allow_outbound_notifications"] = args.allow_outbound_notifications
        if args.allow_queue_dispatch is not None:
            proof_policy["allow_queue_dispatch"] = args.allow_queue_dispatch
        write_json(policy_path, {"proof": proof_policy})
        append_event(root, "proof_policy_updated", {"proof": proof_policy})
        print(f"Wrote {policy_path}")
        return 0

    raise SystemExit("Unknown policy command")


def command_bundle(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    if args.bundle_command == "create":
        task = read_task(root)
        context = read_json(task_manifest_path(root, task))
        manifest, prompt = build_adapter_bundle(root, task, context)
        manifest_path = task_artifact_path(root, BUNDLE_MANIFEST, task["id"])
        write_json(manifest_path, manifest)
        prompt_path = task_artifact_path(root, BUNDLE_PROMPT, task["id"])
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text(prompt, encoding="utf-8")
        mirror_dir(task_artifact_path(root, BUNDLE_DIR, task["id"]), state_path(root, BUNDLE_DIR))
        append_event(root, "bundle_created", {"manifest": str(manifest_path)})
        print(f"Wrote {manifest_path}")
        print(f"Wrote {prompt_path}")
        return 0

    if args.bundle_command == "check":
        task_id = active_task_id(root)
        required = [
            task_file_path(root, task_id),
            active_or_legacy_artifact_path(root, CONTEXT_MANIFEST),
            active_or_legacy_artifact_path(root, BUNDLE_MANIFEST),
            active_or_legacy_artifact_path(root, BUNDLE_PROMPT),
        ]
        missing = [str(path) for path in required if not path.exists()]
        if missing:
            raise SystemExit(f"Bundle incomplete. Missing: {', '.join(missing)}")
        manifest = read_json(active_or_legacy_artifact_path(root, BUNDLE_MANIFEST))
        print(f"bundle: {active_or_legacy_artifact_path(root, BUNDLE_DIR)}")
        print(f"task: {manifest.get('task_id')}")
        print(f"context files: {manifest.get('context', {}).get('included_count')}")
        print(f"prompt: {manifest.get('prompt_path')}")
        return 0

    if args.bundle_command == "show":
        missing = [
            str(active_or_legacy_artifact_path(root, name))
            for name in (BUNDLE_MANIFEST, BUNDLE_PROMPT)
            if not active_or_legacy_artifact_path(root, name).exists()
        ]
        if missing:
            raise SystemExit(f"Bundle incomplete. Missing: {', '.join(missing)}")
        manifest = read_json(active_or_legacy_artifact_path(root, BUNDLE_MANIFEST))
        prompt = active_or_legacy_artifact_path(root, BUNDLE_PROMPT).read_text(encoding="utf-8")
        if args.json:
            print(
                json.dumps(
                    {
                        "manifest": manifest,
                        "prompt": prompt,
                        "prompt_preview": prompt[: args.prompt_chars],
                    },
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(f"task: {manifest.get('task_id')}")
            print(f"goal: {manifest.get('goal')}")
            print(f"context files: {manifest.get('context', {}).get('included_count')}")
            print(f"max_minutes: {manifest.get('budget', {}).get('max_minutes')}")
            print(f"approval required: {manifest.get('proof_requirements', {}).get('approval_required_before_shared_state')}")
            print("prompt preview:")
            print(prompt[: args.prompt_chars])
        return 0

    raise SystemExit("Unknown bundle command")


def build_adapter_bundle(root: Path, task: dict[str, Any], context: dict[str, Any]) -> tuple[dict[str, Any], str]:
    proof_requirements = {
        "required_artifact": task.get("execution", {}).get("required_artifact", "proof_packet"),
        "approval_required_before_shared_state": task.get("approval", {}).get("required_before_shared_state", True),
        "acceptance_checks": task.get("acceptance_checks", []),
        "stop_conditions": task.get("stop_conditions", []),
    }
    manifest = {
        "created_at": utc_now(),
        "task_id": task["id"],
        "goal": task["goal"],
        "worker_role": task.get("worker_role", "builder"),
        "dependencies": task.get("dependencies", []),
        "task_path": str(task_file_path(root, task["id"])),
        "context_manifest_path": str(active_or_legacy_artifact_path(root, CONTEXT_MANIFEST)),
        "prompt_path": str(task_artifact_path(root, BUNDLE_PROMPT, task["id"])),
        "budget": task.get("execution", {}).get("budget", {}),
        "context": {
            "repo": context.get("repo"),
            "included_count": context.get("included_count"),
            "included_bytes": context.get("included_bytes"),
        },
        "proof_requirements": proof_requirements,
        "adapter_contract": {
            "write_progress_to_stdout_or_stderr": True,
            "do_not_merge_publish_or_submit": True,
            "stop_when_blocked_or_budget_exhausted": True,
        },
    }
    prompt = render_bundle_prompt(task, context, manifest)
    return manifest, prompt


def render_bundle_prompt(task: dict[str, Any], context: dict[str, Any], manifest: dict[str, Any]) -> str:
    checks = task.get("acceptance_checks", [])
    stop_conditions = task.get("stop_conditions", [])
    budget = task.get("execution", {}).get("budget", {})
    lines = [
        "# TaskRail Adapter Input",
        "",
        "You are receiving one bounded TaskRail task. Do not merge, publish, submit, or change shared state.",
        "",
        f"Task ID: {task['id']}",
        f"Goal: {task['goal']}",
        f"Worker role: {task.get('worker_role', 'builder')}",
        f"Reason: {task.get('reason', '')}",
        "",
        "## Dependencies",
    ]
    dependencies = task.get("dependencies", [])
    if dependencies:
        lines.extend(f"- {dependency_id}" for dependency_id in dependencies)
    else:
        lines.append("- None.")
    lines.extend(
        [
            "",
            "## Budget",
            f"- max_tokens: {budget.get('max_tokens')}",
            f"- max_minutes: {budget.get('max_minutes')}",
            f"- max_no_progress_checkpoints: {budget.get('max_no_progress_checkpoints')}",
            "",
            "## Context",
            f"- context_manifest_path: {manifest['context_manifest_path']}",
            f"- repo: {context.get('repo')}",
            f"- included_files: {context.get('included_count')}",
            "",
            "## Stop Conditions",
        ]
    )
    lines.extend(f"- {condition}" for condition in stop_conditions)
    lines.extend(["", "## Acceptance Checks"])
    if checks:
        for check in checks:
            if isinstance(check, dict):
                label = check.get("name") or check.get("description") or check.get("command")
                lines.append(f"- {label}")
            else:
                lines.append(f"- {check}")
    else:
        lines.append("- No acceptance checks declared.")
    lines.extend(
        [
            "",
            "## Required Output",
            "- Write useful progress to stdout or stderr.",
            "- If blocked, say exactly what input or permission is missing.",
            "- Leave proof production to TaskRail. Do not claim shared-state approval.",
        ]
    )
    return "\n".join(lines) + "\n"


def command_adapters(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    adapters_path = state_path(root, ADAPTERS_FILE)
    data = read_json_optional(adapters_path, {"adapters": {}})
    adapters = data.setdefault("adapters", {})

    if args.adapters_command == "list":
        if args.json:
            print(json.dumps(data, indent=2, sort_keys=True))
        else:
            print("shell: built-in explicit command adapter")
            for name, config in sorted(adapters.items()):
                print(f"{name}: {config.get('command', '')}")
        return 0

    if args.adapters_command == "add":
        adapters[args.name] = {
            "command": args.command,
            "created_at": utc_now(),
            "note": args.note,
        }
        write_json(adapters_path, data)
        append_event(root, "adapter_configured", {"adapter": args.name})
        print(f"Configured adapter {args.name} in {adapters_path}")
        return 0

    if args.adapters_command == "readiness":
        readiness = build_adapter_readiness(root, args.name, adapters, adapters_path)
        if args.json:
            print(json.dumps(readiness, indent=2, sort_keys=True))
        else:
            state = "ready" if readiness["ready"] else "not-ready"
            print(f"adapter: {readiness['adapter']}")
            print(f"status: {state}")
            print(f"configured: {str(readiness['configured']).lower()}")
            print(f"command_source: {readiness['command_source'] or '-'}")
            print(f"allow_queue_dispatch: {str(readiness['policy']['allow_queue_dispatch']).lower()}")
            if readiness["bundle"]["required"]:
                print(f"bundle_ready: {str(readiness['bundle']['ready']).lower()}")
                if readiness["bundle"]["missing"]:
                    print("missing_bundle_files:")
                    for path in readiness["bundle"]["missing"]:
                        print(f"- {path}")
            if readiness["blocking_reasons"]:
                print("blocking reasons:")
                for reason in readiness["blocking_reasons"]:
                    print(f"- {reason}")
            else:
                print("blocking reasons: none")
        return 0 if readiness["ready"] else 1

    if args.adapters_command == "template":
        if not args.dry and not bool(read_proof_policy(root).get("allow_live_adapter_templates", False)):
            raise SystemExit(
                "Live adapter templates are disabled by policy. "
                "Use --dry or run: taskrail policy set --allow-live-adapter-templates"
            )
        command = adapter_template_command(args.name, args.dry)
        if args.install:
            activation_receipt_path = None
            if not args.dry:
                activation_receipt_path = write_adapter_activation_receipt(root, args.name, command)
            adapters[args.name] = {
                "command": command,
                "created_at": utc_now(),
                "note": "generated dry adapter template" if args.dry else "generated adapter template",
            }
            if activation_receipt_path:
                adapters[args.name]["activation_receipt_path"] = str(activation_receipt_path)
            write_json(adapters_path, data)
            append_event(root, "adapter_template_installed", {"adapter": args.name, "dry": args.dry})
            print(f"Configured adapter {args.name} in {adapters_path}")
            if activation_receipt_path:
                print(f"Wrote activation receipt {activation_receipt_path}")
        print(command)
        return 0

    raise SystemExit("Unknown adapters command")


def command_notifications(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    adapters_path = state_path(root, NOTIFICATION_ADAPTERS_FILE)
    data = read_json_optional(adapters_path, {"adapters": {}})
    adapters = data.setdefault("adapters", {})

    if args.notifications_command == "list":
        if args.json:
            print(json.dumps(data, indent=2, sort_keys=True))
        else:
            for name, config in sorted(adapters.items()):
                enabled = "enabled" if config.get("enabled") else "disabled"
                print(f"{name}: {enabled} {config.get('command', '')}")
        return 0

    if args.notifications_command == "add":
        adapters[args.name] = {
            "command": args.command,
            "enabled": bool(args.enabled),
            "created_at": utc_now(),
            "note": args.note,
        }
        write_json(adapters_path, data)
        append_event(root, "notification_adapter_configured", {"adapter": args.name, "enabled": bool(args.enabled)})
        print(f"Configured notification adapter {args.name} in {adapters_path}")
        return 0

    if args.notifications_command == "emit":
        events = notifications_since(read_notifications(root), args.since)
        event_cursors = [notification_cursor(event) for event in events]
        cursor = event_cursors[-1] if event_cursors else args.since
        enabled_adapters = {
            name: config
            for name, config in adapters.items()
            if bool(config.get("enabled"))
        }
        payload = {
            "created_at": utc_now(),
            "dry": args.dry,
            "since": args.since,
            "cursor": cursor,
            "event_count": len(events),
            "events": events,
            "event_cursors": event_cursors,
            "adapters": adapters,
            "enabled_adapters": sorted(enabled_adapters),
        }
        if args.dry:
            print(json.dumps(payload, indent=2, sort_keys=True))
            return 0

        if not bool(read_proof_policy(root).get("allow_outbound_notifications", False)):
            raise SystemExit(
                "Outbound notification emission is disabled by policy. "
                "Use --dry or run: taskrail policy set --allow-outbound-notifications"
            )

        deliveries: list[dict[str, Any]] = []
        stdin_payload = json.dumps(payload, sort_keys=True)
        receipt_dir = state_path(root, NOTIFICATION_DELIVERIES_DIR, f"emit-{time.time_ns()}")
        receipt_dir.mkdir(parents=True, exist_ok=True)
        for name, config in enabled_adapters.items():
            from .shell import run_check  # same executor as acceptance checks and workers (issue #5); the hook's own role
            completed, _label = run_check(config["command"], cwd=root, timeout=30, input=stdin_payload, role="hook")
            deliveries.append(
                {
                    "adapter": name,
                    "return_code": completed.returncode,
                    "stdout": completed.stdout,
                    "stderr": completed.stderr,
                }
            )
        receipt = {
            "created_at": utc_now(),
            "since": args.since,
            "cursor": cursor,
            "event_count": len(events),
            "enabled_adapters": sorted(enabled_adapters),
            "deliveries": deliveries,
        }
        receipt_path = receipt_dir / "receipt.json"
        write_json(receipt_path, receipt)
        append_event(
            root,
            "notification_emit_completed",
            {"delivery_count": len(deliveries), "receipt_path": str(receipt_path)},
        )
        print(json.dumps({"receipt_path": str(receipt_path), **receipt}, indent=2, sort_keys=True))
        return 0

    raise SystemExit("Unknown notifications command")


def write_adapter_activation_receipt(root: Path, adapter: str, command: str) -> Path:
    manifest_path = active_or_legacy_artifact_path(root, BUNDLE_MANIFEST)
    if not manifest_path.exists():
        raise SystemExit(
            "Live adapter activation requires a bundle manifest hash. "
            "Run: taskrail bundle create"
        )
    policy = read_proof_policy(root)
    receipt = {
        "created_at": utc_now(),
        "adapter": adapter,
        "command": command,
        "policy": policy,
        "bundle_manifest_path": str(manifest_path),
        "bundle_manifest_sha256": file_sha256(manifest_path),
        "credentials_reminder": "Credentials stay outside TaskRail. This receipt records activation only.",
    }
    receipt_dir = state_path(root, ADAPTER_ACTIVATIONS_DIR)
    receipt_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = receipt_dir / f"{adapter}-{time.time_ns()}.json"
    write_json(receipt_path, receipt)
    append_event(
        root,
        "adapter_activation_receipt_created",
        {
            "adapter": adapter,
            "path": str(receipt_path),
            "bundle_manifest_sha256": receipt["bundle_manifest_sha256"],
        },
    )
    return receipt_path


def adapter_template_command(name: str, dry: bool) -> str:
    if not dry:
        templates = {
            "codex": "codex exec --full-auto < .taskrail/bundle/prompt.md",
            "gemini": "gemini --prompt-file .taskrail/bundle/prompt.md",
            "local-agent": "local-agent run --task .taskrail/bundle/manifest.json",
        }
        return templates[name]

    py = '"' + sys.executable.replace("\\", "/") + '"'  # the interpreter TaskRail runs on: plain Windows has no `python3` (issue #5)
    dry_templates = {
        "codex": (
            py + " -c \"from pathlib import Path; "
            "p=Path('.taskrail/bundle/prompt.md'); "
            "print('[codex dry] '+p.read_text()[:200].replace(chr(10),' '))\""
        ),
        "gemini": (
            py + " -c \"from pathlib import Path; "
            "p=Path('.taskrail/bundle/prompt.md'); "
            "print('[gemini dry] '+p.read_text()[:200].replace(chr(10),' '))\""
        ),
        "local-agent": (
            py + " -c \"import json; from pathlib import Path; "
            "m=json.loads(Path('.taskrail/bundle/manifest.json').read_text()); "
            "print('[local-agent dry] '+m['task_id']+' '+m['goal'])\""
        ),
    }
    return dry_templates[name]


def command_contract(args: argparse.Namespace) -> int:
    root = current_root()
    ensure_initialized(root)
    task = read_json(task_file_path(root, args.task_id or active_task_id(root)))
    state = state_path(root)
    if args.contract_command == "freeze":
        boundary.require_authority("taskrail contract freeze")  # changing what counts as success is not the worker's decision
        c = verify.freeze_contract(state, task, reason=args.reason or "re-frozen by user", reseal=True)
        append_event(root, "contract_frozen", {"task_id": task["id"], "version": c["version"], "contract_sha": c["contract_sha"]})
    else:
        c = verify.latest_contract(state, task["id"])
        if not c:
            raise SystemExit("No frozen contract for this task. Run: taskrail contract freeze")
    problems = verify.contract_problems(state, task)
    print(json.dumps({"version": c["version"], "contract_sha": c["contract_sha"], "objective": c["objective"], "mandatory_checks": [x["name"] for x in c["acceptance"] if x["mandatory"]],
                      "optional_checks": [x["name"] for x in c["acceptance"] if not x["mandatory"]], "check_commands": {x["name"]: x.get("command") for x in c["acceptance"]},
                      "deliverables": c["deliverables"], "level": c["verification"]["level"],
                      "problems": problems, "trust": verify.trust_level()}, indent=2))
    return 1 if problems else 0


def _checks_authored_note(task: dict[str, Any]) -> str:
    """Who wrote the acceptance checks, when it was not the owner: a verdict is only as meaningful as the checks behind it."""
    ctx = task.get("checks_authored_in")
    if not ctx:
        return ""
    return (f"note: this task and its acceptance checks were created from inside a TaskRail {ctx} context, not by you. "
            "A passing verdict shows the checks pass; read the checks (`taskrail verify status`, the contract) before relying on it.")


def command_verify(args: argparse.Namespace) -> int:
    if getattr(args, "verify_command", None) == "plan":  # no task needed: the orchestrator fills this in during its planning turn
        print(json.dumps(verify.PLAN_TEMPLATE, indent=2))
        return 0
    if getattr(args, "verify_command", None) == "profiles":
        print(json.dumps(profiles.describe(), indent=2))
        return 0
    root = current_root()
    ensure_initialized(root)
    task = read_json(task_file_path(root, args.task_id or active_task_id(root)))
    state, policy = state_path(root), read_proof_policy(root)
    sub = getattr(args, "verify_command", None)
    if sub == "stop":
        if not args.condition:
            raise SystemExit("stop claim: --condition ID is required (a declared stop condition, or any id to request a human assessment)")
        try:
            claim = verify.add_stop_claim(state, task, args.condition, args.note, args.evidence or [], root)
        except ValueError as exc:
            raise SystemExit(f"stop claim: {exc}")
        append_event(root, "stop_claimed", {"task_id": task["id"], "condition": claim["condition"]})
        print(json.dumps(claim, indent=2, sort_keys=True) + "\nRun `taskrail verify` to have TaskRail check whether the stop was warranted.")
        return 0
    if sub == "attest":
        boundary.require_authority("taskrail verify attest")  # an assessment made from inside the worker's process tree is not independent
        att = verify.add_attestation(state, task, args.level, args.verdict, args.by, args.note, root, "stop" if args.subject == "stop" else "work")
        append_event(root, "verification_attested", {"task_id": task["id"], "level": att["level"], "verdict": att["verdict"], "by": att["by"]})
        print(json.dumps(att, indent=2, sort_keys=True))
        return 0
    if sub == "packet":
        # what an independent reviewer gets: the contract and the deliverable identities, never the worker's own conclusion
        c = verify.latest_contract(state, task["id"]) or {}
        res = read_json_optional(state_path(root, "verifications", f"{task['id']}.json"))
        pk = {"objective": c.get("objective"), "criteria": c.get("acceptance"), "constraints": c.get("constraints"), "deliverables": c.get("deliverables"),
              "deliverable_digests": verify.bound_artifacts(root, c)[0], "deterministic_evidence": res.get("checks"),
              "stop_claim": verify.load_stop_claim(state, task["id"]), "stop_conditions": c.get("stop_conditions"),
              "instructions": "Judge only whether the deliverables meet the objective and criteria. Do not assume the worker's summary is true."}
        print(json.dumps(pk, indent=2, sort_keys=True))
        return 0
    if sub == "status":
        st = verify.current_state(state, root, task, policy)
    else:
        with writers.task_lock(state, task["id"]), writers.checking(root, state, task["id"]):
            task = read_json(task_file_path(root, task["id"]))
            unclosed = close_sessions(root, task)
            if unclosed:
                raise SystemExit(f"No check was run: {unclosed}")
            mark = writers.before_checks(root, state, task["id"])
            results = evaluate_acceptance_checks(root, task)
            rec = record_verification(root, task, results, policy, mark)
            task["verification"] = {"status": rec["status"], "record_sha": rec["record_sha"], "checked_at": rec["created_at"]}
            save_task(root, task)
        append_event(root, "verification_recorded", {"task_id": task["id"], "status": rec["status"]})
        st = verify.current_state(state, root, task, policy)
    nxt = verify.escalation(task, st)
    uncovered = ((task.get("verification_plan") or {}).get("unverifiable")) or []
    out = {"task_id": task["id"], "status": st["status"], "fresh": st["fresh"], "reasons": st["reasons"], "next": nxt, "trust": verify.trust_level(), "not_covered": uncovered}
    text = f"{st['status']}{'' if st['fresh'] else ' (stale)'}: {'; '.join(st['reasons']) or 'all mandatory criteria have passing evidence'}\nnext: {nxt['next']} ({nxt['who']}) - {nxt['why']}"
    rows = (st.get("record") or {}).get("checks", [])
    optional = verdict.optional_failures(rows)
    out["optional_failed"] = [r["name"] for r in optional]
    if optional:
        text += "\n" + verdict.optional_note(rows)
    last_run = task.get("execution", {}).get("last_run")
    beyond = strict_problems(last_run, {"failures": verdict.policy_shortfall(rows, policy)}) if st["status"] == "verified" else []
    if beyond:
        out["also_required_for_approval"] = beyond
        text += f"\nnote: this answers whether the work passes its checks. `taskrail proof --strict` and `taskrail approve` also ask for a normal end of the worker and the project's proof policy: {'; '.join(beyond)}."
    authored = _checks_authored_note(task)
    if authored:
        out["checks_authored_in"] = task["checks_authored_in"]
        text += "\n" + authored
    skipped = verify.skipped_attestation_rows(state, task["id"])
    if skipped:
        out["skipped_attestation_rows"] = skipped
        text += f"\nnote: {skipped} attestation line(s) were ignored as malformed, unknown or not validly signed"
    if uncovered:
        text += "\nnot covered by any check: " + "; ".join(map(str, uncovered))
    print(json.dumps(out, indent=2) if args.json else text)
    return {"verified": 0, "failed": 1, "stopped": 3}.get(st["status"], 2)


def command_gate(args: argparse.Namespace) -> int:
    """Fail closed: the gate passes only when a valid approval record covers the current state of an existing task.
    publish and submit send work outside, so they also need a signature and explicitly declared files."""
    leaves = args.action in ("publish", "submit")
    files = list(getattr(args, "file", None) or [])
    if files and not leaves:
        raise SystemExit("--file applies to `gate publish` and `gate submit` only.")
    root = current_root()
    ensure_initialized(root)
    task_id = getattr(args, "task_id", None) or active_task_id(root)

    def blocked(reason: str, message: str, detail: list[str] | None = None) -> None:
        append_event(root, "gate_blocked", {"action": args.action, "task_id": task_id, "reason": reason, **({"detail": detail} if detail else {})})
        raise SystemExit(f"Blocked {args.action}: {message}")

    task_path = task_file_path(root, task_id)
    if not task_path.exists():
        blocked("task_missing", f"task {task_id} does not exist, so nothing can be approved for it.")
    try:
        task = read_json(task_path)
    except SystemExit as exc:
        blocked("task_unusable", str(exc))
    proof_path = task_artifact_path(root, PROOF_PACKET, task_id)
    if not proof_path.exists() and task_id == active_task_id(root):
        proof_path = active_or_legacy_artifact_path(root, PROOF_PACKET)
    proof = read_json(proof_path)
    if proof.get("task_id") != task_id:
        blocked("proof_mismatch", f"the proof packet is for task {proof.get('task_id')!r}, not for task {task_id}. Run `taskrail proof` for this task.")
    record = verify.load_approval(state_path(root), task_id)
    if not record and (proof.get("approval") or {}).get("status") != "approved":
        blocked("approval_missing", "proof exists but approval is not recorded.")
    problems = verify.approval_problems(state_path(root), root, task, proof.get("approval"), read_proof_policy(root))
    extra = verify.publication_problems(state_path(root), root, task, files) if leaves else []
    if problems:
        blocked("approval_invalid", f"the approval no longer covers the current work ({'; '.join(problems)}). Re-verify and approve again."
                + (" Also: " + " ".join(extra) if extra else ""), problems + extra)
    if extra:
        blocked("not_publishable", " ".join(extra), extra)
    trust = verify.trust_level()
    append_event(root, "gate_passed", {"action": args.action, "task_id": task_id, "approval_sha": record.get("approval_sha"), "trust": trust})
    print(f"Gate passed for {args.action}. Approval is recorded: task {task_id}, approved by {record.get('approved_by')} at {record.get('approved_at')}"
          + (" (accepted without verified evidence)" if record.get("accepted_unverified") else "") + f". Trust: {trust}.")
    if leaves:
        named = files or (verify.latest_contract(state_path(root), task_id) or {}).get("deliverables") or []
        print("Approved for publication, and nothing else: " + ", ".join(map(str, named)))
    if trust == "local-unsealed":
        print("Note: no signing key or seal directory is configured here, so this gate cannot tell a forged approval from a real one. "
              "See docs/TRUST_BOUNDARY.md.", file=sys.stderr)
    return 0


def command_export(args: argparse.Namespace) -> int:
    """Bundle a redacted copy of a task's records and captured output (`--raw`: as they are). The records on disk are not changed."""
    root = current_root()
    ensure_initialized(root)
    task = read_task(root)
    required_paths = [
        (TASK_SPEC, task_file_path(root, task["id"])),
        (CONTEXT_MANIFEST, active_or_legacy_artifact_path(root, CONTEXT_MANIFEST)),
        (EVENT_LOG, state_path(root, EVENT_LOG)),
        (PROOF_PACKET, active_or_legacy_artifact_path(root, PROOF_PACKET)),
    ]
    missing = [name for name, path in required_paths if not path.exists()]
    if missing:
        raise SystemExit(f"Cannot export. Missing: {', '.join(missing)}")

    export_dir = state_path(root, EXPORTS_DIR)
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = export_dir / f"taskrail-bundle-{'raw-' if args.raw else ''}{stamp}.tar.gz"
    files = [(path, f"{STATE_DIR}/{name}") for name, path in required_paths]
    for folder, arc in ((task_artifact_dir(root, task["id"]), f"{TASK_ARTIFACTS_DIR}/{task['id']}"), (state_path(root, ARTIFACTS_DIR), ARTIFACTS_DIR)):
        if folder.exists():
            files += redact.files_under(folder, f"{STATE_DIR}/{arc}")
    notice = redact.write_bundle(out, files, root, f"{STATE_DIR}/EXPORT-NOTICE.json", {"created_at": utc_now(), "task_id": task["id"]}, args.raw)
    append_event(root, "bundle_exported", {"path": str(out), "redacted": notice["redacted"]})
    print(f"Wrote {out}")
    print_export_notice(notice)
    return 0


def _task_or_none(root: Path, task_id: str | None) -> dict[str, Any] | None:
    try:
        if task_id:
            path = task_file_path(root, task_id)
            return read_json(path) if path.exists() else None
        return read_task(root)
    except (SystemExit, OSError, ValueError):
        return None


def command_allowance(args: argparse.Namespace) -> int:
    from . import zen as zenmod
    root = current_root()
    task = _task_or_none(root, args.task_id)
    if task is None:
        print(json.dumps({"schema_version": 1, "error": "task not found"}) if args.json else "No such task.", file=sys.stdout if args.json else sys.stderr)
        return 1
    a = zenmod.economic_allowance(task)
    if args.json:
        print(json.dumps(a, indent=2, sort_keys=True))
    else:
        show = lambda v: "unknown" if v is None else v  # noqa: E731
        print(f"Task {a['task']}: authorized {show(a['authorized'])} tokens, recorded {show(a['recorded'])}, reserved {show(a['reserved'])}, "
              f"remaining {show(a['remaining'])}. Money: unknown (not task-scoped).")
        for u in a["unknown"]:
            print(f"  unknown: {u}")
    return 0


def command_capacity(args: argparse.Namespace) -> int:
    from . import zen as zenmod
    if args.workers < 1:
        raise SystemExit("--workers must be at least 1")
    root = current_root()
    task = _task_or_none(root, args.task_id)
    econ = zenmod.economic_allowance(task) if task else None
    econ_limit = None
    if econ and econ["remaining"] is not None and args.worker_tokens:
        econ_limit = econ["remaining"] // args.worker_tokens
    hw = zenmod.check(workers=args.workers, mib=args.mib, cores=args.cores, pool_mib=args.pool_mib, workspace=root) if zenmod.mode() != "off" else None
    out = zenmod.combine(econ_limit, hw, args.workers)
    out["economic"] = econ
    out["hardware"] = hw
    if econ_limit is None:
        out["economic_note"] = ("no task" if not task else "no token budget" if econ["remaining"] is None else "pass --worker-tokens") + ": economic limit unknown"
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
    else:
        hl = out["hardware_limit"] if out["hardware_limit"] is not None else f"unknown ({(hw or {}).get('reason', 'Zen off')})"
        el = out["economic_limit"] if out["economic_limit"] is not None else f"unknown ({out.get('economic_note')})"
        print(f"Recommended: {out['recommended']} of {args.workers} workers (economic limit {el}; hardware limit {hl}). Advisory; nothing reserved.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="taskrail",
        description="Local agent task harness with budget, checkpoints, proof, and approval gates.",
    )
    from . import __version__
    parser.add_argument("--version", action="version", version=f"taskrail {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Initialize .taskrail state in the current directory.")
    init_parser.add_argument("--name", help="Project name for local TaskRail state.")
    init_parser.set_defaults(func=command_init)

    new_parser = subparsers.add_parser("new", help="Create a bounded task spec.")
    new_parser.add_argument("goal", help="One job the worker should complete.")
    new_parser.add_argument("--reason", help="Why this task matters.")
    new_parser.add_argument("--allow", action="append", help="Allowed path. Can be repeated.")
    new_parser.add_argument("--exclude", action="append", help="Excluded path. Can be repeated.")
    new_parser.add_argument("--constraint", action="append", help="Constraint. Can be repeated.")
    new_parser.add_argument("--check", action="append", help="Acceptance check. Prefix with cmd: to run it.")
    new_parser.add_argument("--check-command", action="append", help="Executable acceptance check command.")
    new_parser.add_argument("--stop", action="append", help="Stop condition. Can be repeated.")
    new_parser.add_argument("--optional-check", action="append", help="Optional acceptance check (same syntax as --check); its failure does not block verification.")
    new_parser.add_argument("--deliverable", action="append", help="Expected deliverable path (file or directory). Bound into the contract and the evidence. Can be repeated.")
    new_parser.add_argument("--level", choices=list(verify.LEVELS), default="L1", help="Verification level: L1 deterministic (default), L2 semantic review, L3 elevated review, L4 human.")
    new_parser.add_argument("--stop-condition", action="append", metavar="KIND:ID:DESC[:CHECK]", help="Declare, before work starts, a condition under which stopping is correct (escalation|conflict|authorization|refusal) and optionally the check that proves it. Repeatable.")
    new_parser.add_argument("--verification-plan", metavar="FILE", help="JSON verification plan written during planning (see `taskrail verify plan`): success, evidence, recomputable, assumptions, invariants, unverifiable.")
    new_parser.add_argument("--consequential", action="store_true", help="Marks the outcome as externally consequential: verified work still needs human approval before any gated action.")
    new_parser.add_argument("--depends-on", action="append", default=[], help="Task id this task depends on. Can be repeated.")
    new_parser.add_argument("--role", choices=sorted(WORKER_ROLES), default="builder", help="Worker role for this task.")
    new_parser.add_argument("--agent-command", help="Worker command to use later.")
    new_parser.add_argument("--model-route", help="Model/tool route label.")
    new_parser.add_argument("--max-tokens", type=int, default=250_000)
    new_parser.add_argument("--isolation", choices=["openshell"], help="The worker may run only in the OpenShell sandbox set up with `taskrail isolate`. Without it nothing starts.")
    new_parser.add_argument("--max-usd", type=float, help="Dollar limit for all worker runs of the task together, at list price. Needs workers whose model and tokens are known (docs/WORKER_USAGE.md).")
    new_parser.add_argument("--max-minutes", type=float, default=45)
    new_parser.add_argument("--max-no-progress-checkpoints", type=int, default=2)
    new_parser.set_defaults(func=command_new)

    tasks_parser = subparsers.add_parser("tasks", help="List or select TaskRail tasks.")
    tasks_subparsers = tasks_parser.add_subparsers(dest="tasks_command", required=True)
    tasks_list = tasks_subparsers.add_parser("list", help="List indexed tasks.")
    tasks_list.add_argument("--json", action="store_true", help="Emit JSON.")
    tasks_list.set_defaults(func=command_tasks)
    tasks_show = tasks_subparsers.add_parser("show", help="Show one task spec.")
    tasks_show.add_argument("task_id", nargs="?", help="Task id. Defaults to active task.")
    tasks_show.add_argument("--json", action="store_true", help="Emit JSON.")
    tasks_show.set_defaults(func=command_tasks)
    tasks_use = tasks_subparsers.add_parser("use", help="Select active task.")
    tasks_use.add_argument("task_id", help="Task id to activate.")
    tasks_use.set_defaults(func=command_tasks)

    github_parser = subparsers.add_parser("github", help="Local GitHub-shaped import/export helpers.")
    github_subparsers = github_parser.add_subparsers(dest="github_command", required=True)
    github_issue = github_subparsers.add_parser("issue", help="Import or export issue-shaped TaskRail data.")
    github_issue_subparsers = github_issue.add_subparsers(dest="issue_command", required=True)
    github_issue_import = github_issue_subparsers.add_parser("import", help="Create a task from a local issue JSON or Markdown fixture.")
    github_issue_import.add_argument("source", help="Local issue JSON or Markdown fixture path.")
    github_issue_import.add_argument("--json", action="store_true", help="Emit JSON.")
    github_issue_import.set_defaults(func=command_github)
    github_issue_export = github_issue_subparsers.add_parser("export", help="Write a Markdown proof summary for a GitHub issue comment.")
    github_issue_export.add_argument("--task", dest="task_id", help="Task id to export. Defaults to active task.")
    github_issue_export.add_argument("--json", action="store_true", help="Emit JSON.")
    github_issue_export.add_argument("--raw", action="store_true", help="Do not redact (private use only).")
    github_issue_export.set_defaults(func=command_github)

    queue_parser = subparsers.add_parser("queue", help="Inspect local runnable/blocked task queue.")
    queue_subparsers = queue_parser.add_subparsers(dest="queue_command", required=True)
    queue_status = queue_subparsers.add_parser("status", help="Write and show local queue state.")
    queue_status.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_status.set_defaults(func=command_queue)
    queue_next = queue_subparsers.add_parser("next", help="Select the next runnable task without running it.")
    queue_next.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_next.set_defaults(func=command_queue)
    queue_plan = queue_subparsers.add_parser("plan", help="Dry-render runnable queue dispatch plan.")
    queue_plan.add_argument("--dry", action="store_true", help="Required. Render plan without executing tasks.")
    queue_plan.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_plan.add_argument("--limit", type=int, help="Maximum runnable tasks to include.")
    queue_plan.set_defaults(func=command_queue)
    queue_dispatch = queue_subparsers.add_parser("dispatch", help="Explicitly dispatch the first planned queue task.")
    queue_dispatch.add_argument("--dry-run", action="store_true", help="Run only the dry-run worker for the first planned task.")
    queue_dispatch.add_argument("--preflight", action="store_true", help="Check the first planned dispatch without running workers or writing a receipt.")
    queue_dispatch.add_argument("--proof", action="store_true", help="After a successful dispatch, run strict proof checks and record the result.")
    queue_dispatch.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatch.set_defaults(func=command_queue)
    queue_dispatches = queue_subparsers.add_parser("dispatches", help="Inspect local queue dispatch receipts.")
    queue_dispatches_subparsers = queue_dispatches.add_subparsers(dest="dispatches_command", required=True)
    queue_dispatches_list = queue_dispatches_subparsers.add_parser("list", help="List queue dispatch receipts.")
    queue_dispatches_list.add_argument("--task", dest="task_id", help="Filter by selected task id.")
    queue_dispatches_list.add_argument("--status", choices=["completed", "failed", "started"], help="Filter by dispatch receipt status.")
    queue_dispatches_list.add_argument("--proof-status", choices=["pass", "fail", "none"], help="Filter by proof policy status.")
    queue_dispatches_list.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_list.set_defaults(func=command_queue)
    queue_dispatches_show = queue_dispatches_subparsers.add_parser("show", help="Show one queue dispatch receipt.")
    queue_dispatches_show.add_argument("receipt", help="Dispatch id, receipt path, or dispatch directory path.")
    queue_dispatches_show.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_show.set_defaults(func=command_queue)
    queue_dispatches_prune = queue_dispatches_subparsers.add_parser("prune", help="Dry-run queue dispatch receipt cleanup planning.")
    queue_dispatches_prune.add_argument("--dry-run", action="store_true", help="Plan cleanup without deleting receipts.")
    queue_dispatches_prune.add_argument("--keep", type=int, required=True, help="Number of newest receipts to keep.")
    queue_dispatches_prune.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_prune.set_defaults(func=command_queue)
    queue_dispatches_artifacts = queue_dispatches_subparsers.add_parser("artifacts", help="Show artifact paths recorded by one queue dispatch receipt.")
    queue_dispatches_artifacts.add_argument("receipt", help="Dispatch id, receipt path, or dispatch directory path.")
    queue_dispatches_artifacts.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_artifacts.set_defaults(func=command_queue)
    queue_dispatches_verify = queue_dispatches_subparsers.add_parser("verify", help="Check recorded queue dispatch receipt paths exist.")
    queue_dispatches_verify.add_argument("receipt", help="Dispatch id, receipt path, or dispatch directory path.")
    queue_dispatches_verify.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_verify.set_defaults(func=command_queue)
    queue_dispatches_export = queue_dispatches_subparsers.add_parser("export", help="Export one queue dispatch receipt and recorded files.")
    queue_dispatches_export.add_argument("receipt", help="Dispatch id, receipt path, or dispatch directory path.")
    queue_dispatches_export.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_export.add_argument("--raw", action="store_true", help="Do not redact (private use only).")
    queue_dispatches_export.set_defaults(func=command_queue)
    queue_dispatches_exports = queue_dispatches_subparsers.add_parser("exports", help="Inspect queue dispatch export bundles.")
    queue_dispatches_exports_subparsers = queue_dispatches_exports.add_subparsers(dest="exports_command", required=True)
    queue_dispatches_exports_list = queue_dispatches_exports_subparsers.add_parser("list", help="List queue dispatch export bundles.")
    queue_dispatches_exports_list.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_list.set_defaults(func=command_queue)
    queue_dispatches_exports_show = queue_dispatches_exports_subparsers.add_parser("show", help="Show one queue dispatch export bundle.")
    queue_dispatches_exports_show.add_argument("export", help="Export filename or path.")
    queue_dispatches_exports_show.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_show.set_defaults(func=command_queue)
    queue_dispatches_exports_prune = queue_dispatches_exports_subparsers.add_parser("prune", help="Dry-run queue dispatch export cleanup planning.")
    queue_dispatches_exports_prune.add_argument("--dry-run", action="store_true", help="Plan cleanup without deleting export bundles.")
    queue_dispatches_exports_prune.add_argument("--keep", type=int, required=True, help="Number of newest export bundles to keep.")
    queue_dispatches_exports_prune.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_prune.set_defaults(func=command_queue)
    queue_dispatches_exports_delete = queue_dispatches_exports_subparsers.add_parser("delete", help="Delete one queue dispatch export bundle.")
    queue_dispatches_exports_delete.add_argument("export", help="Export filename or path.")
    queue_dispatches_exports_delete.add_argument("--confirm-delete", action="store_true", required=True, help="Confirm deletion of one export tarball.")
    queue_dispatches_exports_delete.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_delete.set_defaults(func=command_queue)
    queue_dispatches_exports_deletions = queue_dispatches_exports_subparsers.add_parser("deletions", help="Inspect queue dispatch export deletion receipts.")
    queue_dispatches_exports_deletions_subparsers = queue_dispatches_exports_deletions.add_subparsers(dest="deletions_command", required=True)
    queue_dispatches_exports_deletions_list = queue_dispatches_exports_deletions_subparsers.add_parser("list", help="List queue dispatch export deletion receipts.")
    queue_dispatches_exports_deletions_list.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_deletions_list.set_defaults(func=command_queue)
    queue_dispatches_exports_deletions_show = queue_dispatches_exports_deletions_subparsers.add_parser("show", help="Show one queue dispatch export deletion receipt.")
    queue_dispatches_exports_deletions_show.add_argument("deletion", help="Deletion id, receipt path, or deletion directory path.")
    queue_dispatches_exports_deletions_show.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_deletions_show.set_defaults(func=command_queue)
    queue_dispatches_exports_deletions_path = queue_dispatches_exports_deletions_subparsers.add_parser("path", help="Print one queue dispatch export deletion receipt path.")
    queue_dispatches_exports_deletions_path.add_argument("deletion", help="Deletion id, receipt path, or deletion directory path.")
    queue_dispatches_exports_deletions_path.add_argument("--json", action="store_true", help="Emit JSON.")
    queue_dispatches_exports_deletions_path.set_defaults(func=command_queue)

    context_parser = subparsers.add_parser("context", help="Create a context manifest from a repo/folder.")
    context_parser.add_argument("--repo", default=".", help="Repo or folder to manifest.")
    context_parser.add_argument("--max-file-bytes", type=int, default=250_000)
    context_parser.add_argument("--max-excluded", type=int, default=200)
    context_parser.add_argument("--task", dest="task_id", help="Task the manifest is for. Defaults to the active task.")
    context_parser.set_defaults(func=command_context)

    run_parser = subparsers.add_parser("run", help="Run a dry-run worker or controlled adapter command.")
    run_parser.add_argument("--dry", action="store_true", help="Simulate worker execution with no API calls.")
    run_parser.add_argument("--adapter", help="Adapter label for a controlled live command run.")
    run_parser.add_argument("--command", help="Shell command to execute as the worker.")
    run_parser.add_argument("--instructions", help="Text for the worker agent approved with `taskrail authorize` or setup-openclaw, in place of --command.")
    run_parser.add_argument("--task", dest="task_id", help="Task to run (it becomes the active one). Defaults to the active task. Use it when several tasks run at once.")
    run_parser.set_defaults(func=command_run)

    authorize_parser = subparsers.add_parser("authorize", help="Allow an agent that uses TaskRail through MCP to start a named worker and checks in this project.")
    authorization.add_arguments(authorize_parser)
    authorize_parser.set_defaults(func=authorization.command)

    isolate_parser = subparsers.add_parser("isolate", help="Set up an OpenClaw worker that can work only inside an OpenShell sandbox (docs/OPENSHELL.md).")
    isolation.add_arguments(isolate_parser)
    isolate_parser.set_defaults(func=isolation.command)

    proof_parser = subparsers.add_parser("proof", help="Create a proof packet.")
    proof_parser.add_argument("proof_command", nargs="?", choices=["attach"], help="Optional proof subcommand.")
    proof_parser.add_argument("--summary", help="Proof summary.")
    proof_parser.add_argument("--check-acceptance", action="store_true", help="Run executable acceptance checks.")
    proof_parser.add_argument("--strict", action="store_true", help="Return nonzero if any proof or acceptance check fails.")
    proof_parser.add_argument("--screenshot", help="Attach screenshot evidence by local path when using proof attach.")
    proof_parser.add_argument("--label", help="Evidence label when using proof attach.")
    proof_parser.add_argument("--note", default="", help="Evidence note when using proof attach.")
    proof_parser.add_argument("--json", action="store_true", help="Emit JSON when using proof attach.")
    proof_parser.add_argument("--task", dest="task_id", help="Task to prove. Defaults to the active task. Use it when several tasks run at once.")
    proof_parser.set_defaults(func=command_proof)

    status_parser = subparsers.add_parser("status", help="Show compact current TaskRail state.")
    status_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    status_parser.set_defaults(func=command_status)

    dashboard_parser = subparsers.add_parser("dashboard", help="Show one-screen terminal dashboard for the active task.")
    dashboard_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    dashboard_parser.set_defaults(func=command_dashboard)

    inspect_parser = subparsers.add_parser("inspect", help="View active context and proof packet together.")
    inspect_parser.add_argument("--task", dest="task_id", help="Task id to inspect. Defaults to active task.")
    inspect_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    inspect_parser.set_defaults(func=command_inspect)

    approvals_parser = subparsers.add_parser("approvals", help="Inspect tasks waiting for human approval.")
    approvals_subparsers = approvals_parser.add_subparsers(dest="approvals_command", required=True)
    approvals_list = approvals_subparsers.add_parser("list", help="List proof-ready tasks waiting for approval.")
    approvals_list.add_argument("--json", action="store_true", help="Emit JSON.")
    approvals_list.set_defaults(func=command_approvals)

    review_parser = subparsers.add_parser("review", help="Show compact proof review with failing artifact paths.")
    review_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    review_parser.add_argument("--strict", action="store_true", help="Return nonzero if any proof check failed.")
    review_parser.set_defaults(func=command_review)

    policy_parser = subparsers.add_parser("policy", help="Show or update proof policy.")
    policy_subparsers = policy_parser.add_subparsers(dest="policy_command", required=True)
    policy_show = policy_subparsers.add_parser("show", help="Show proof policy.")
    policy_show.add_argument("--json", action="store_true", help="Emit JSON.")
    policy_show.set_defaults(func=command_policy)
    policy_explain = policy_subparsers.add_parser("explain", help="Explain current proof policy and proof-blocking reasons.")
    policy_explain.add_argument("--json", action="store_true", help="Emit JSON.")
    policy_explain.set_defaults(func=command_policy)
    policy_set = policy_subparsers.add_parser("set", help="Update proof policy.")
    policy_set.add_argument("--required-acceptance-passes", type=int)
    pending_group = policy_set.add_mutually_exclusive_group()
    pending_group.add_argument("--allow-pending-manual-checks", dest="allow_pending_manual_checks", action="store_true")
    pending_group.add_argument("--disallow-pending-manual-checks", dest="allow_pending_manual_checks", action="store_false")
    shell_group = policy_set.add_mutually_exclusive_group()
    shell_group.add_argument("--allow-shell-adapter", dest="allow_shell_adapter", action="store_true")
    shell_group.add_argument("--disallow-shell-adapter", dest="allow_shell_adapter", action="store_false")
    live_template_group = policy_set.add_mutually_exclusive_group()
    live_template_group.add_argument("--allow-live-adapter-templates", dest="allow_live_adapter_templates", action="store_true")
    live_template_group.add_argument("--disallow-live-adapter-templates", dest="allow_live_adapter_templates", action="store_false")
    outbound_notifications_group = policy_set.add_mutually_exclusive_group()
    outbound_notifications_group.add_argument("--allow-outbound-notifications", dest="allow_outbound_notifications", action="store_true")
    outbound_notifications_group.add_argument("--disallow-outbound-notifications", dest="allow_outbound_notifications", action="store_false")
    queue_dispatch_group = policy_set.add_mutually_exclusive_group()
    queue_dispatch_group.add_argument("--allow-queue-dispatch", dest="allow_queue_dispatch", action="store_true")
    queue_dispatch_group.add_argument("--disallow-queue-dispatch", dest="allow_queue_dispatch", action="store_false")
    policy_set.add_argument("--dependency-gate", choices=sorted(DEPENDENCY_GATES))
    policy_set.set_defaults(
        func=command_policy,
        allow_pending_manual_checks=None,
        allow_shell_adapter=None,
        allow_live_adapter_templates=None,
        allow_outbound_notifications=None,
        allow_queue_dispatch=None,
        dependency_gate=None,
    )

    bundle_parser = subparsers.add_parser("bundle", help="Create or check model-adapter input bundles.")
    bundle_subparsers = bundle_parser.add_subparsers(dest="bundle_command", required=True)
    bundle_create = bundle_subparsers.add_parser("create", help="Create adapter input bundle files.")
    bundle_create.set_defaults(func=command_bundle)
    bundle_check = bundle_subparsers.add_parser("check", help="Check adapter input bundle files.")
    bundle_check.set_defaults(func=command_bundle)
    bundle_show = bundle_subparsers.add_parser("show", help="Review adapter input bundle prompt and manifest summary.")
    bundle_show.add_argument("--json", action="store_true", help="Emit JSON.")
    bundle_show.add_argument("--prompt-chars", type=int, default=1200, help="Prompt preview character count.")
    bundle_show.set_defaults(func=command_bundle)

    adapters_parser = subparsers.add_parser("adapters", help="List or configure explicit worker adapters.")
    adapters_subparsers = adapters_parser.add_subparsers(dest="adapters_command", required=True)
    adapters_list = adapters_subparsers.add_parser("list", help="List configured adapters.")
    adapters_list.add_argument("--json", action="store_true", help="Emit JSON.")
    adapters_list.set_defaults(func=command_adapters)
    adapters_add = adapters_subparsers.add_parser("add", help="Add an adapter command.")
    adapters_add.add_argument("name", help="Adapter name.")
    adapters_add.add_argument("--command", required=True, help="Command this adapter runs.")
    adapters_add.add_argument("--note", default="", help="Human note for this adapter.")
    adapters_add.set_defaults(func=command_adapters)
    adapters_readiness = adapters_subparsers.add_parser("readiness", help="Check whether a configured adapter is ready without executing it.")
    adapters_readiness.add_argument("name", help="Adapter name.")
    adapters_readiness.add_argument("--json", action="store_true", help="Emit JSON.")
    adapters_readiness.set_defaults(func=command_adapters)
    adapters_template = adapters_subparsers.add_parser("template", help="Print or install adapter command template.")
    adapters_template.add_argument("name", choices=sorted(MODEL_ADAPTERS), help="Adapter template name.")
    adapters_template.add_argument("--dry", action="store_true", help="Use credential-free local dry template.")
    adapters_template.add_argument("--install", action="store_true", help="Install the template into adapters.json.")
    adapters_template.set_defaults(func=command_adapters)

    notifications_parser = subparsers.add_parser("notifications", help="Configure or dry-render local notification adapters.")
    notifications_subparsers = notifications_parser.add_subparsers(dest="notifications_command", required=True)
    notifications_list = notifications_subparsers.add_parser("list", help="List notification adapters.")
    notifications_list.add_argument("--json", action="store_true", help="Emit JSON.")
    notifications_list.set_defaults(func=command_notifications)
    notifications_add = notifications_subparsers.add_parser("add", help="Add a notification adapter command.")
    notifications_add.add_argument("name", help="Adapter name.")
    notifications_add.add_argument("--command", required=True, help="Command this notification adapter runs.")
    notifications_add.add_argument("--note", default="", help="Human note for this adapter.")
    notifications_enabled_group = notifications_add.add_mutually_exclusive_group()
    notifications_enabled_group.add_argument("--enabled", dest="enabled", action="store_true")
    notifications_enabled_group.add_argument("--disabled", dest="enabled", action="store_false")
    notifications_add.set_defaults(func=command_notifications, enabled=False)
    notifications_emit = notifications_subparsers.add_parser("emit", help="Emit or dry-render pending local notification events.")
    notifications_emit.add_argument("--dry", action="store_true", help="Render payload without executing adapter commands.")
    notifications_emit.add_argument("--since", help="Only include events after this notification cursor.")
    notifications_emit.set_defaults(func=command_notifications)

    approve_parser = subparsers.add_parser("approve", help="Record human approval for a proof packet.")
    approve_parser.add_argument("--task", dest="task_id", help="Task id to approve. Defaults to active task.")
    approve_parser.add_argument("--by", default="human", help="Approver label.")
    approve_parser.add_argument("--note", default="", help="Approval note.")
    approve_parser.add_argument("--accept-unverified", action="store_true", help="Record an explicit human decision to approve work whose verification is inconclusive or stale (needs --note). Failed verification can never be approved.")
    approve_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    approve_parser.set_defaults(func=command_approve)

    reject_parser = subparsers.add_parser("reject", help="Record human rejection for a proof packet.")
    reject_parser.add_argument("--task", dest="task_id", help="Task id to reject. Defaults to active task.")
    reject_parser.add_argument("--by", default="human", help="Reviewer label.")
    reject_parser.add_argument("--note", default="", help="Rejection or revision note.")
    reject_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    reject_parser.set_defaults(func=command_reject)

    revise_parser = subparsers.add_parser("revise", help="Request one more revision for a proof packet.")
    revise_parser.add_argument("--task", dest="task_id", help="Task id to revise. Defaults to active task.")
    revise_parser.add_argument("--by", default="human", help="Reviewer label.")
    revise_parser.add_argument("--note", default="", help="Revision note.")
    revise_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    revise_parser.set_defaults(func=command_revise)

    verify_parser = subparsers.add_parser("verify", help="Run the frozen acceptance contract and record a verification (exit 0 verified, 1 failed, 2 inconclusive).")
    verify_parser.add_argument("verify_command", nargs="?", choices=["status", "attest", "packet", "profiles", "plan", "stop"], help="status: re-check freshness only; attest: record an L2/L3/L4 assessment; packet: reviewer packet.")
    verify_parser.add_argument("--task", dest="task_id")
    verify_parser.add_argument("--level", choices=["L2", "L3", "L4"], default="L2")
    verify_parser.add_argument("--verdict", choices=["pass", "fail"])
    verify_parser.add_argument("--subject", choices=["work", "stop"], default="work", help="attest: assess the work (default) or a recorded stop claim.")
    verify_parser.add_argument("--condition", help="stop: id of the stop condition being claimed.")
    verify_parser.add_argument("--evidence", action="append", help="stop: workspace file supporting the claim (repeatable); its digest is recorded.")
    verify_parser.add_argument("--by", default="reviewer")
    verify_parser.add_argument("--note", default="")
    verify_parser.add_argument("--json", action="store_true")
    verify_parser.set_defaults(func=command_verify)

    contract_parser = subparsers.add_parser("contract", help="Show or deliberately re-freeze the task's acceptance contract.")
    contract_parser.add_argument("contract_command", nargs="?", choices=["show", "freeze"], default="show")
    contract_parser.add_argument("--task", dest="task_id")
    contract_parser.add_argument("--reason")
    contract_parser.set_defaults(func=command_contract)

    budget_parser = subparsers.add_parser("budget", help="Show what a task has used of its limits, or change its token or dollar limit.")
    budget_parser.add_argument("--task", dest="task_id", help="Task id. Defaults to the active task.")
    budget_parser.add_argument("--max-tokens", type=int, help="New limit in total, including what is already used.")
    budget_parser.add_argument("--max-usd", type=float, help="New dollar limit in total, including what is already used.")
    budget_parser.add_argument("--reason")
    budget_parser.set_defaults(func=command_budget)

    gate_parser = subparsers.add_parser("gate", help="Check whether a shared-state action is allowed.")
    gate_parser.add_argument("action", choices=["merge", "publish", "submit"], help="Action to gate.")
    gate_parser.add_argument("--task", dest="task_id", help="Task whose approval is checked. Defaults to the active task.")
    gate_parser.add_argument("--file", action="append", metavar="PATH", help="publish/submit: a file or directory you are about to publish. It must be a declared, approved deliverable or lie inside one. Can be repeated. Default: all declared deliverables.")
    gate_parser.set_defaults(func=command_gate)

    export_parser = subparsers.add_parser("export", help="Export a redacted task, context, log, and proof bundle.")
    export_parser.add_argument("--raw", action="store_true", help="Do not redact: pack the private records as they are (do not share).")
    export_parser.set_defaults(func=command_export)

    resources_parser = subparsers.add_parser("resources", help="Resource accounting: subscription, metered, promo, free and local intelligence (see `resources -h`).", add_help=False)
    resources_parser.add_argument("rest", nargs=argparse.REMAINDER)
    resources_parser.set_defaults(func=lambda a: __import__("taskrail.resources", fromlist=["main"]).main(a.rest))

    allowance_parser = subparsers.add_parser("allowance", help="Remaining economic authorization for a task (machine-readable, schema 1; unknowns stay null).")
    allowance_parser.add_argument("task_id", nargs="?", help="Task id (default: the active task).")
    allowance_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    allowance_parser.set_defaults(func=command_allowance)

    capacity_parser = subparsers.add_parser("capacity", help="Recommended local worker count: the lower of the economic and (optional Zen) hardware limits.")
    capacity_parser.add_argument("--workers", type=int, required=True, help="Workers you want to run.")
    capacity_parser.add_argument("--task", dest="task_id", help="Task whose token budget is the economic limit (default: the active task, if any).")
    capacity_parser.add_argument("--worker-tokens", type=int, help="Worst-case tokens per worker; without it the economic limit is unknown.")
    capacity_parser.add_argument("--mib", type=int, help="Peak MiB per worker for the hardware forecast (default TASKRAIL_ZEN_MIB or 1024).")
    capacity_parser.add_argument("--cores", type=float, help="CPU cores per worker (default TASKRAIL_ZEN_CORES or 1).")
    capacity_parser.add_argument("--pool-mib", type=int, help="Shared memory ceiling passed to Zen.")
    capacity_parser.add_argument("--json", action="store_true", help="Emit JSON.")
    capacity_parser.set_defaults(func=command_capacity)

    codex_parser = subparsers.add_parser("codex", help="Codex subscription provider: status, templates, validation (see `codex -h`).", add_help=False)
    codex_parser.add_argument("rest", nargs=argparse.REMAINDER)
    codex_parser.set_defaults(func=lambda a: __import__("taskrail.codexpro", fromlist=["main"]).main(a.rest))

    setup_oc_parser = subparsers.add_parser("setup-openclaw", help="One-step OpenClaw setup: register taskrail-mcp for a project, install the skill, self-check.")
    __import__("taskrail.setup_openclaw", fromlist=["add_arguments"]).add_arguments(setup_oc_parser)
    setup_oc_parser.set_defaults(func=lambda a: __import__("taskrail.setup_openclaw", fromlist=["run"]).run(a))

    return parser


def main(argv: list[str] | None = None) -> int:
    boundary.printable_output()
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("stats", "report", "optimize", "help"):  # local accounting, reporting, assessment, discovery
        from .impact_cli import DISPATCH
        return DISPATCH[argv[0]](argv[1:])
    if argv and argv[0] in ("resources", "codex"):  # these own their argument parsing (including -h)
        import importlib
        return importlib.import_module({"resources": "taskrail.resources", "codex": "taskrail.codexpro"}[argv[0]]).main(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
