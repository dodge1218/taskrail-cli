"""MCP stdio server for TaskRail.

Approval stays human-only: approve/reject/revise are intentionally not exposed here so an
agent cannot approve its own work or bypass TaskRail's review gate.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

PROTOCOL_VERSION = "2025-06-18"  # the newest revision this server implements
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")  # tools/list, tools/call, ping and initialize are wire-compatible across these
SERVER_INFO = {"name": "taskrail", "version": "0.2.0"}
WORKDIR = "."


TOOLS = {
    "taskrail_init": {
        "description": "Initialize TaskRail state in the server's working directory (idempotent; needed once before other tools in a new project).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    "taskrail_status": {
        "description": "Show compact current TaskRail state.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    "taskrail_tasks": {
        "description": "List indexed TaskRail tasks.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    "taskrail_new": {
        "description": "Create a bounded TaskRail task spec.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
                "check_command": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "max_tokens": {"type": "integer"},
                "max_minutes": {"type": "number"},
                "agent_command": {"type": "string"},
                "allow": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": ["goal"],
            "additionalProperties": False,
        },
    },
    "taskrail_use": {
        "description": "Select the active TaskRail task.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string"},
            },
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
    "taskrail_context": {
        "description": "Create a context manifest for a repo or folder.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "default": "."},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_run": {
        "description": "Run a dry worker or controlled adapter command.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dry": {"type": "boolean", "default": True},
                "adapter": {"type": "string"},
                "command": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_proof": {
        "description": "Create a proof packet with strict policy checks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_acceptance": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_review": {
        "description": "Show compact proof review.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    "taskrail_gate": {
        "description": "Check whether a merge, publish, or submit gate would pass.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["merge", "publish", "submit"]},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
}


def emit(message: dict) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def emit_result(request_id, result: dict) -> None:
    emit({"jsonrpc": "2.0", "id": request_id, "result": result})


def emit_error(request_id, code: int, message: str) -> None:
    emit({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


def require_object(value, name: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    return value


def require_string(value, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    return value


def require_string_list(value, name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{name} must be a list of strings")
    return value


def require_int(value, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    return value


def require_number(value, name: str) -> int | float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{name} must be a number")
    return value


def require_bool(value, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def build_cli_args(tool_name: str, arguments: dict) -> list[str]:
    if tool_name == "taskrail_init":
        return ["init"]
    if tool_name == "taskrail_status":
        return ["status"]
    if tool_name == "taskrail_tasks":
        return ["tasks", "list"]
    if tool_name == "taskrail_new":
        goal = require_string(arguments.get("goal"), "goal")
        cli_args = ["new"]
        for command in require_string_list(arguments.get("check_command"), "check_command"):
            cli_args.append("--check-command=" + command)  # =form: a value that starts with "-" must not be parsed as a flag
        if "max_tokens" in arguments:
            cli_args.extend(["--max-tokens", str(require_int(arguments["max_tokens"], "max_tokens"))])
        if "max_minutes" in arguments:
            cli_args.extend(["--max-minutes", str(require_number(arguments["max_minutes"], "max_minutes"))])
        if "agent_command" in arguments:
            cli_args.append("--agent-command=" + require_string(arguments["agent_command"], "agent_command"))
        for allowed in require_string_list(arguments.get("allow"), "allow"):
            cli_args.append("--allow=" + allowed)
        # "--" so a goal that starts with "-" is never parsed as a flag
        return [*cli_args, "--", goal]
    if tool_name == "taskrail_use":
        task_id = require_string(arguments.get("task_id"), "task_id")
        from .verify import check_task_id
        check_task_id(task_id)  # one identifier grammar for every interface: no separators, no '..', max 128
        return ["tasks", "use", "--", task_id]
    if tool_name == "taskrail_context":
        repo = arguments.get("repo", ".")
        return ["context", "--repo", require_string(repo, "repo")]
    if tool_name == "taskrail_run":
        dry = arguments.get("dry", True)
        require_bool(dry, "dry")
        if dry:
            return ["run", "--dry"]
        cli_args = ["run", "--adapter", require_string(arguments.get("adapter"), "adapter")]
        if "command" in arguments:
            cli_args.append("--command=" + require_string(arguments["command"], "command"))
        return cli_args
    if tool_name == "taskrail_proof":
        check_acceptance = arguments.get("check_acceptance", True)
        require_bool(check_acceptance, "check_acceptance")
        cli_args = ["proof"]
        if check_acceptance:
            cli_args.append("--check-acceptance")
        cli_args.append("--strict")
        return cli_args
    if tool_name == "taskrail_review":
        return ["review"]
    if tool_name == "taskrail_gate":
        action = require_string(arguments.get("action"), "action")
        if action not in {"merge", "publish", "submit"}:
            raise ValueError("action must be one of: merge, publish, submit")
        return ["gate", action]
    raise ValueError(f"unknown tool: {tool_name}")


def run_tool(tool_name: str, arguments: dict) -> dict:
    cli_args = build_cli_args(tool_name, arguments)
    completed = subprocess.run(
        [sys.executable, "-m", "taskrail.cli", *cli_args],
        cwd=WORKDIR,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        check=False,
    )
    chunks = []
    if completed.stdout:
        chunks.append("stdout:\n" + completed.stdout.rstrip("\n"))
    if completed.stderr:
        chunks.append("stderr:\n" + completed.stderr.rstrip("\n"))
    if not chunks:
        chunks.append(f"Command exited with code {completed.returncode} and produced no output.")
    return {
        "content": [{"type": "text", "text": "\n\n".join(chunks)}],
        "isError": completed.returncode != 0,
    }


def handle_request(message: dict) -> dict | None:
    method = message["method"]
    params = require_object(message.get("params"), "params")
    if method == "initialize":
        # MCP lifecycle: if the client's requested version is supported, answer with it; otherwise answer with the newest one
        # we support and let the client decide whether to continue or disconnect.
        asked = params.get("protocolVersion")
        # a client that omits the field is out of spec; be liberal and answer with our newest
        return {
            "protocolVersion": asked if asked in SUPPORTED_VERSIONS else PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {
            "tools": [
                {
                    "name": name,
                    "description": metadata["description"],
                    "inputSchema": metadata["inputSchema"],
                }
                for name, metadata in TOOLS.items()
            ]
        }
    if method == "tools/call":
        tool_name = require_string(params.get("name"), "name")
        if tool_name not in TOOLS:
            raise ValueError(f"unknown tool: {tool_name}")
        arguments = require_object(params.get("arguments"), "arguments")
        return run_tool(tool_name, arguments)
    if method == "ping":
        return {}
    raise LookupError(method)


def main() -> int:
    # MCP messages are UTF-8 JSON; don't let a Windows console code page decode them
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            emit_error(None, -32700, f"Parse error: {exc.msg}")
            continue

        request_id = message.get("id") if isinstance(message, dict) else None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
            if request_id is not None or not isinstance(message, dict):
                emit_error(request_id, -32600, "Invalid Request")
            continue

        try:
            result = handle_request(message)
        except LookupError:
            if "id" in message:
                emit_error(request_id, -32601, f"Method not found: {message['method']}")
            continue
        except ValueError as exc:
            if "id" in message:
                emit_error(request_id, -32602, str(exc))
            continue
        except Exception as exc:
            if "id" in message:
                emit_error(request_id, -32000, str(exc))
            continue

        if result is not None and "id" in message:
            emit_result(request_id, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
