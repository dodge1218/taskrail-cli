"""MCP stdio server for TaskRail.

Approval stays human-only: approve/reject/revise are not exposed here. Two things back that up. Every CLI command
this server runs is marked TASKRAIL_CONTEXT=mcp, and whatever `taskrail_run` launches is marked as a worker and gets
no signing key, so `taskrail approve` refuses to run from either. That refusal is a guard against accidents: an MCP
client that can also run arbitrary commands as the same OS user is stopped only by signed approvals whose key it cannot
read (docs/TRUST_BOUNDARY.md).
"""

from __future__ import annotations

import collections
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

PROTOCOL_VERSION = "2025-06-18"  # the newest revision this server implements
SUPPORTED_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")  # tools/list, tools/call, ping and initialize are wire-compatible across these
SERVER_INFO = {"name": "taskrail", "version": "0.2.1"}
WORKDIR = "."


TOOLS = {
    "taskrail_do": {
        "description": "The whole job in ONE call: creates the task, asks for permission if something is not allowed yet, starts the approved worker, runs the acceptance check, starts the worker once more with "
                       "the reason if the check fails, and returns the verdict, tokens and cost. Use this instead of the single tools. If it returns a list for the user, nothing has started: show the list, end "
                       "your turn, and call it again with only `task_id` after the answer.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "The user's whole requirement, complete: the worker sees only this, not the conversation. TaskRail adds the folder, the files and the check."},
                "check_command": {"type": "array", "items": {"type": "string"}, "description": "Acceptance checks, each ONE complete command line, exactly as the user gave it."},
                "deliverable": {"type": "array", "items": {"type": "string"}, "description": "Paths of files the task must produce or change, no descriptions."},
                "max_tokens": {"type": "integer", "description": "Only if the user named a number of tokens (default 250,000). Never guess one."},
                "max_usd": {"type": "number", "description": "Dollar limit at list price, if the user named an amount."},
                "max_minutes": {"type": "number", "description": "Time limit of one worker start, in minutes."},
                "isolation": {"type": "string", "enum": ["openshell"], "description": "If the user wants the worker to run in a sandbox. Without a working sandbox nothing starts. The checks run outside it: prefer checks that read the worker's files over checks that execute them."},
                "command": {"type": "string", "description": "Only for an approved worker COMMAND, exact text. Leave it out for the approved worker agent."},
                "corrections": {"type": "integer", "description": "How many times the worker agent may start again after a failed check (0 to 3, default 1). A number you name holds for the whole task."},
                "ask_first": {"type": "boolean", "description": "true if the user wants to see the permissions before anything starts."},
                "uses": {"type": "array", "items": {"type": "string"}, "description": "Outside services the work needs, one plain sentence each."},
                "estimate": {"type": "string", "description": "Your estimate of cost and time for the permission list, a few words."},
                "task_id": {"type": "string", "description": "Go on with this task: after the user's answer, or for another correction. Then no goal, check or limits."},
                "instructions": {"type": "string", "description": "Only with task_id: what the worker must correct now."},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_init": {
        "description": "Initialize TaskRail state in the server's working directory (idempotent; needed once before other tools in a new project).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    "taskrail_stats": {
        "description": "Read-only: local TaskRail resource use and net savings (week, month, lifetime, run rate) from the local ledger. No network, no changes.",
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
                    "description": "Acceptance checks. Each item is ONE complete shell command line, e.g. [\"python3 -m pytest -q\"]; do not split a command into words.",
                },
                "max_tokens": {"type": "integer", "description": "Token budget for the task; a run is refused once recorded usage reaches it. Only when the user names a number of tokens; otherwise leave it out (default 250,000). Do not estimate one: a single agent turn often counts 30,000 to 120,000 tokens, mostly re-read context."},
                "max_usd": {"type": "number", "description": "Dollar limit for the task at list price, when the user names an amount. A worker started through taskrail-router or taskrail-usage-wrap, with a model that has a price, is checked against it. Any other command still runs and cannot be stopped by it; if it reports no cost, the rest of the limit counts as used."},
                "max_minutes": {"type": "number", "description": "Wall-clock limit per run in minutes; the worker is stopped when it is reached."},
                "isolation": {"type": "string", "enum": ["openshell"], "description": "The worker may run only in the OpenShell sandbox the user set up; otherwise nothing starts. The checks run outside it: prefer checks that read the worker's files over checks that execute them."},
                "agent_command": {"type": "string"},
                "allow": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "deliverable": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Files or directories the task must produce. Verification and approval are bound to their contents. "
                                   "Without any, the whole workspace is bound.",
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
                "task_id": {"type": "string", "description": "Task to use. Default: the active task. Name it when several tasks run at once."},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_run": {
        "description": "Run the active task's worker. Call taskrail_context first. By default this is a DRY run (checkpoint only, nothing executes); to execute, pass dry=false together with adapter and command. The command runs on the TaskRail server's machine, in the project folder; then call taskrail_proof.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dry": {"type": "boolean", "default": True, "description": "true (default): nothing executes. false: execute the command through the adapter."},
                "adapter": {"type": "string", "description": "Worker adapter for a live run, e.g. \"shell\" (used only when dry=false)."},
                "instructions": {"type": "string", "description": "Live run with the worker AGENT the user approved (authorize --worker): what it must do, as plain text. Refused when only commands are approved. Never together with command."},
                "task_id": {"type": "string", "description": "Task to use. Default: the active task. Name it when several tasks run at once."},
                "command": {"type": "string", "description": "Live run with another worker command line. Refused unless the user approved exactly this text (taskrail authorize --command). Never together with instructions."},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_permission": {
        "description": "Ask the user for permission with one numbered list (files, worker, checks, your other uses) for the active task. Call it after taskrail_new when something is not allowed yet, or "
                       "when you will use an outside service. It shows what is already allowed, and grants nothing itself: a person answers in the client's own prompt or in a terminal. "
                       "With `request`: read the answer. With `request` and `refuse`: record the numbers the user said no to in the chat.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uses": {"type": "array", "items": {"type": "string"}, "description": "What you need besides the files, the worker and the task's checks, one plain sentence each, e.g. \"look up exchange rates on example.com\"."},
                "command": {"type": "string", "description": "Exact worker command line to ask for. Leave it out to use the user's worker agent."},
                "days": {"type": "integer", "description": "Ask for this many days, for later tasks too (1 to 90). Default: this task only."},
                "estimate": {"type": "string", "description": "Your estimate of cost and time, in a few words."},
                "task_id": {"type": "string", "description": "Task to use. Default: the active task."},
                "request": {"type": "string", "description": "ID of an earlier request."},
                "refuse": {"type": "array", "items": {"type": "integer"}, "description": "Only with request: numbers the user refused in the chat. A yes cannot be passed on."},
            },
            "additionalProperties": False,
        },
    },
    "taskrail_proof": {
        "description": "Run the task's acceptance check on the TaskRail server's machine and create a proof packet. Call it after every run; running the check yourself elsewhere does not count.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "check_acceptance": {"type": "boolean", "default": True},
                "task_id": {"type": "string", "description": "Task to use. Default: the active task. Name it when several tasks run at once."},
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


def task_option(arguments: dict) -> list[str]:
    if "task_id" not in arguments:
        return []
    from .verify import check_task_id
    return ["--task=" + check_task_id(require_string(arguments["task_id"], "task_id"))]


def build_cli_args(tool_name: str, arguments: dict) -> list[str]:
    if tool_name == "taskrail_init":
        return ["init"]
    if tool_name == "taskrail_status":
        return ["status"]
    if tool_name == "taskrail_stats":
        return ["stats"]
    if tool_name == "taskrail_tasks":
        return ["tasks", "list"]
    if tool_name == "taskrail_new":
        goal = require_string(arguments.get("goal"), "goal")
        cli_args = ["new"]
        for command in require_string_list(arguments.get("check_command"), "check_command"):
            cli_args.append("--check-command=" + command)  # =form: a value that starts with "-" must not be parsed as a flag
        if "max_tokens" in arguments:
            cli_args.extend(["--max-tokens", str(require_int(arguments["max_tokens"], "max_tokens"))])
        if "max_usd" in arguments:
            cli_args.extend(["--max-usd", str(require_number(arguments["max_usd"], "max_usd"))])
        if "max_minutes" in arguments:
            cli_args.extend(["--max-minutes", str(require_number(arguments["max_minutes"], "max_minutes"))])
        if "agent_command" in arguments:
            cli_args.append("--agent-command=" + require_string(arguments["agent_command"], "agent_command"))
        for allowed in require_string_list(arguments.get("allow"), "allow"):
            cli_args.append("--allow=" + allowed)
        if "isolation" in arguments:
            cli_args.append("--isolation=" + require_string(arguments["isolation"], "isolation"))
        for deliverable in require_string_list(arguments.get("deliverable"), "deliverable"):
            cli_args.append("--deliverable=" + deliverable)
        # "--" so a goal that starts with "-" is never parsed as a flag
        return [*cli_args, "--", goal]
    if tool_name == "taskrail_use":
        task_id = require_string(arguments.get("task_id"), "task_id")
        from .verify import check_task_id
        check_task_id(task_id)  # one identifier grammar for every interface: no separators, no '..', max 128
        return ["tasks", "use", "--", task_id]
    if tool_name == "taskrail_context":
        repo = require_string(arguments.get("repo", "."), "repo")
        root = os.path.realpath(WORKDIR)
        target = os.path.realpath(os.path.join(root, repo))
        if os.path.commonpath([root, target]) != root:  # an agent may read context only inside the server's own workspace
            raise ValueError("repo must be inside the server's workspace")
        return ["context", "--repo", repo, *task_option(arguments)]
    if tool_name == "taskrail_run":
        dry = arguments.get("dry", True)
        require_bool(dry, "dry")
        if dry:
            return ["run", "--dry", *task_option(arguments)]
        cli_args = ["run", "--adapter", require_string(arguments.get("adapter"), "adapter"), *task_option(arguments)]
        if "command" in arguments:
            cli_args.append("--command=" + require_string(arguments["command"], "command"))
        if "instructions" in arguments:
            cli_args.append("--instructions=" + require_string(arguments["instructions"], "instructions"))
        return cli_args
    if tool_name == "taskrail_proof":
        check_acceptance = arguments.get("check_acceptance", True)
        require_bool(check_acceptance, "check_acceptance")
        cli_args = ["proof", *task_option(arguments)]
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


TOOL_TIMEOUT_S = 900.0  # a hung command must not hold the server loop (and ping) forever; override with TASKRAIL_MCP_TOOL_TIMEOUT


def tool_timeout() -> float:
    try:
        v = float(os.environ.get("TASKRAIL_MCP_TOOL_TIMEOUT", TOOL_TIMEOUT_S))
        return v if v > 0 else TOOL_TIMEOUT_S
    except ValueError:
        return TOOL_TIMEOUT_S


CLIENT_ASKS = False  # the client said it can put a question to its user (MCP elicitation)
WAITING: collections.deque = collections.deque()  # messages that arrived while a question was open


def ask_person(message: str) -> str | None:
    """Put a question to the person through the client's own prompt. None: no answer. The model does not see this exchange and cannot answer it."""
    ask_id = f"taskrail-{uuid.uuid4().hex}"
    emit({"jsonrpc": "2.0", "id": ask_id, "method": "elicitation/create", "params": {"message": message, "requestedSchema": {
        "type": "object", "properties": {"answer": {"type": "string", "title": "Your answer", "description": "all, none, 1,3 or: all except 4"}}, "required": ["answer"]}}})
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except (ValueError, RecursionError):
            m = None
        if not isinstance(m, dict):
            WAITING.append(line)
        elif "method" not in m and m.get("id") == ask_id:
            result = m.get("result")
            content = result.get("content") if isinstance(result, dict) and result.get("action") == "accept" else None
            answer = content.get("answer") if isinstance(content, dict) else None
            return answer if isinstance(answer, str) and answer.strip() else None
        elif m.get("method") == "ping" and "id" in m:
            emit_result(m["id"], {})
        elif m.get("method") == "notifications/cancelled":
            return None
        else:
            WAITING.append(line)
    return None


def permission(arguments: dict) -> str:
    from . import authorization, boundary, consent
    if "request" in arguments:
        req = consent.read(WORKDIR, require_string(arguments["request"], "request"))
        if "refuse" in arguments:
            no = arguments["refuse"]
            if not isinstance(no, list) or any(type(n) is not int for n in no):
                raise ValueError("refuse must be a list of numbers")
            consent.refuse(WORKDIR, req, no)
        return consent.for_agent(WORKDIR, req)
    if "refuse" in arguments:
        raise ValueError("refuse needs the request it belongs to")
    task_option(arguments)  # one identifier grammar
    req = consent.read(WORKDIR, consent.create(
        WORKDIR, uses=require_string_list(arguments.get("uses"), "uses"), command=require_string(arguments["command"], "command") if "command" in arguments else None,
        days=require_int(arguments["days"], "days") if "days" in arguments else None, estimate=require_string(arguments["estimate"], "estimate") if "estimate" in arguments else "",
        task_id=arguments.get("task_id")))
    # a worker that starts this server itself would be at the other end of the question
    if "open" not in consent.states(WORKDIR, req) or not CLIENT_ASKS or boundary.context():
        return consent.for_agent(WORKDIR, req)
    note = ""
    for _ in range(3):
        files, before = consent.pins(WORKDIR, req), consent.revision(WORKDIR)
        answer = ask_person(note + consent.render(WORKDIR, req, consent.HOW_TO_ANSWER))
        if answer is None:
            return consent.for_agent(WORKDIR, req, "The user was asked in the client's own prompt and gave no answer. Nothing was changed.")
        try:
            yes, days = consent.parse(answer, len(req["items"]), consent._refused(WORKDIR, req))
            consent.record(WORKDIR, req, yes, days, files, "in the client's own prompt", before)
        except (ValueError, authorization.Changed) as exc:  # say why and ask again
            note = f"{exc} Nothing was changed yet.\n\n"
            continue
        return consent.for_agent(WORKDIR, req)
    return consent.for_agent(WORKDIR, req, "The user's answer could not be understood. Nothing was changed.")


def run_cli(cli_args: list[str], timeout: float):
    from . import authorization
    from .shell import run_tree  # the whole process tree is stopped on timeout, not only the direct child
    return run_tree(authorization.python_argv("cli.main", *cli_args), cwd=WORKDIR, timeout=timeout,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8", "TASKRAIL_CONTEXT": "mcp"})  # requests come from an agent: no human decisions


NEW_ONLY = ("goal", "check_command", "deliverable", "max_tokens", "max_usd", "max_minutes", "isolation", "uses", "estimate", "ask_first")
QUIET = ("Wrote ", "Run run-", "Active task:", "No context list yet")


def do_task(arguments: dict) -> tuple[str, bool]:
    """Every step of a job, one after another, without a model in between. Each step is the same command the single tools start, so it meets the
    same refusals: this adds no right. Returns (text for the agent, is it an error)."""
    from . import authorization, cli, consent
    begin = time.monotonic()
    end = begin + tool_timeout()
    if not 0 <= require_int(arguments.get("corrections", 1), "corrections") <= 3:
        raise ValueError("corrections must be 0 to 3")
    if "command" in arguments:
        require_string(arguments["command"], "command")
    said: list[str] = []

    def step(tool: str, args: dict, spare: float = 0.0) -> tuple[int, str, str]:
        left = end - time.monotonic() - spare
        if left < 1:
            raise subprocess.TimeoutExpired(tool, tool_timeout())
        done = run_cli(build_cli_args(tool, args), left)
        text = "\n".join(x for x in (done.stdout or "").splitlines() if x.strip() and not x.startswith(QUIET))
        return done.returncode, "\n".join(x for x in (text, (done.stderr or "").strip()) if x), "\n" + (done.stdout or "")

    if "task_id" in arguments:
        given = [k for k in NEW_ONLY if k in arguments]
        if given:
            raise ValueError(f"task_id goes on with an existing task; leave out: {', '.join(given)}. For other work start a new task without task_id.")
        task_id = task_option(arguments)[0][len("--task="):]
    else:
        if "instructions" in arguments:
            raise ValueError("instructions goes with task_id. For a new task put the whole requirement into goal.")
        if not require_string_list(arguments.get("check_command"), "check_command"):
            raise ValueError("check_command is needed: without a check nothing can be verified. Ask the user, or write a small check and say that you wrote it.")
        for f in require_string_list(arguments.get("deliverable"), "deliverable"):
            if re.search(r"\s", f) and not os.path.splitext(f)[1] and not (Path(WORKDIR) / f).exists():  # it would fail the proof as a missing file and cost a needless correction
                raise ValueError(f"deliverable takes paths of files or folders, not a description: {f[:80]}")
        for tool, args in (("taskrail_init", {}), ("taskrail_new", {k: arguments[k] for k in ("goal", "check_command", "deliverable", "max_tokens", "max_usd", "max_minutes", "isolation") if k in arguments})):
            code, text, raw = step(tool, args)
            if code:
                return text, True
        task_id = re.search(r"\nActive task: (\S+)", raw).group(1)  # not the active task: another program may have chosen a different one meanwhile
    said.append(f"Task {task_id}")
    # What the caller chose for this task holds for later calls too, also when it names only the task_id. It gives no right: a command must still be allowed.
    note = cli.task_artifact_dir(Path(WORKDIR), task_id) / "do.json"
    before = cli.read_json(note) if note.exists() else {}
    if "command" in arguments and "task_id" in arguments and arguments["command"] != before.get("command"):
        raise ValueError("this task was started without this command. Leave command out, or start a new task for another worker.")
    if arguments.get("corrections", 0) > before.get("corrections", 3):
        raise ValueError(f"this task allows {before['corrections']} corrections, and that limit is not raised later. More attempts need a new task; ask the user.")
    chosen = {**before, **{k: arguments[k] for k in ("corrections", "command", "uses") if k in arguments}}
    again, command, starts = chosen.get("corrections", 1), chosen.get("command"), chosen.get("starts", 0)
    if "corrections" in arguments and "corrections" not in before:
        chosen["corrections"] = again = again + starts  # named for what comes now
    if "corrections" in chosen:  # a limit somebody named counts for the whole task; without one, a later call may correct again
        if starts > again:
            return f"Task {task_id}: the {again + 1} worker start(s) allowed for this task are used. Nothing has started. Tell the user what is still wrong; more attempts need a new task and the user's yes.", True
        again -= starts
    note.parent.mkdir(parents=True, exist_ok=True)
    cli.write_json(note, chosen)
    resume = f"Nothing has started. After the answer call taskrail_do with task_id \"{task_id}\"."

    want = {"task_id": task_id, **{k: chosen[k] for k in ("command", "uses") if k in chosen}, **({"estimate": arguments["estimate"]} if "estimate" in arguments else {})}
    first = arguments.get("ask_first", False)
    require_bool(first, "ask_first")
    if first or want.get("uses") or consent.missing(WORKDIR, task_id, command):
        text = permission(want)
        req = consent.read(WORKDIR, text.split()[1])
        states = consent.states(WORKDIR, req)
        go = "open" not in states and all(s == "allowed" for s, (k, _) in zip(states, req["items"]) if k in ("worker", "command"))
        if not go or (first and not consent.answered(WORKDIR, req)):
            return f"{text}\n\n{resume if first or 'open' in states else 'Nothing has started.'}", False
        if time.monotonic() - begin > 60:  # the client's clock runs too: a worker started now could be cut off
            return f"{text}\n\nAllowed, but nothing has started yet. Call taskrail_do now with task_id \"{task_id}\".", False

    task = cli.read_json(cli.task_file_path(Path(WORKDIR), task_id))
    every = consent.create(WORKDIR, command=command, task_id=task_id, write=False)
    refused = {v for s, (k, v) in zip(consent.states(WORKDIR, every), every["items"]) if k == "check" and s == "refused"}
    checks = [c["command"] for c in task.get("acceptance_checks", []) if c.get("command") and c["command"] not in refused]  # do not send the worker after a check the person said no to
    # A Windows batch file cannot take quotes and some other characters safely (boundary.py refuses them). In TaskRail's own words they are left out then; the goal stays as it is.
    plain = (lambda s: re.sub(r'["%&|<>^!\s]+', " ", s)) if authorization.is_batch(WORKDIR) else str
    brief = " ".join(filter(None, (
        task["goal"].strip(), plain(" ".join(filter(None, (f"Project folder: {os.path.realpath(WORKDIR)}.",
        f"Files to deliver: {', '.join(map(str, task['deliverables']))}." if task.get("deliverables") else "",
        f"Your work is accepted only if this passes, started in that folder: {'; '.join(checks)}. You may read it; do not change it. " if checks else "",
        "Do the work yourself, now, without questions, without TaskRail and without other agents. If the project has written rules for such a change (documentation, tests, change notes), read and follow them. Change nothing beyond that. Wait for every command you start before you end. End with one short sentence.")))))))
    asked = require_string(arguments["instructions"], "instructions") if "instructions" in arguments else ""
    fix = ""
    no = authorization.told(WORKDIR, task_id).strip()
    if no:
        said.append("Name in your report what was left out. The worker was told: " + no)
    code = 1
    try:
        for n in range(again + 1):
            text = brief + (" This is a correction: earlier work is already in the files. Keep what works and correct this, also for similar cases: " + plain("\n".join(filter(None, (asked, fix)))) if asked or fix else "")
            if plain is not str and plain(text) != text:  # the user's own words have characters such a program cannot take: hand them over in a file
                sheet = note.with_name(f"brief-{starts + n + 1}.txt")  # one per start: what each worker was told stays readable
                if plain(str(sheet)) != str(sheet):
                    raise ValueError(f"The worker is a Windows batch file and cannot take the path {sheet}. Nothing has started. Move the project to a folder without special characters, or approve another worker program.")
                sheet.write_text(text, encoding="utf-8")
                text = plain(f"Read this file first. It is your whole task. Do what it says: {sheet}")
            if end - time.monotonic() - min(60.0, tool_timeout() / 10) < 1:  # before the start is counted
                raise subprocess.TimeoutExpired("taskrail_run", tool_timeout())
            cli.write_json(note, {**chosen, "starts": starts + n + 1})
            t0 = time.monotonic()
            code, out, ran = step("taskrail_run", {"dry": False, "adapter": "shell", "task_id": task_id, **({"command": command} if command else {"instructions": text})}, min(60.0, tool_timeout() / 10))  # time for the check
            took = time.monotonic() - t0
            said.append(f"Worker start {n + 1}: {out}")
            if "\nRun run-" not in ran:
                cli.write_json(note, {**chosen, "starts": starts + n})  # refused, or the budget is used up: the reason is in the text
                code = 1
                break
            code, verdict, _ = step("taskrail_proof", {"task_id": task_id})
            if code == 0 and "Verification: verified" not in verdict:  # the exit code alone is not enough
                code = 1
            said.append(f"Check {n + 1}: {verdict}")
            if code == 0 or command or "Verification: failed" not in verdict or n == again:
                break
            if end - time.monotonic() < max(tool_timeout() / 2, 1.5 * took + 60):  # a correction that is cut off leaves half a change
                said.append("There was not enough time left in this call for a correction.")
                break
            fix = "\n".join(x for x in verdict.splitlines() if not x.startswith(("Worker tokens", "Proof created")))
    except subprocess.TimeoutExpired:
        code = 1
        said.append(f"Stopped after {time.monotonic() - begin:.0f}s, the limit of one call (TASKRAIL_MCP_TOOL_TIMEOUT). The task is kept: taskrail_status shows its state, taskrail_proof runs the check.")
    if code == 0:
        said.append("VERDICT OF TASKRAIL: verified. Tell the user in plain words: what was asked and done, that the check (say who wrote it) passed when TaskRail ran it, that nothing beyond it was verified, what failed on the way, "
                    "the worker's tokens and cost as shown (unknown stays unknown). This chat is not in these numbers.")
    else:
        said.append("VERDICT OF TASKRAIL: NOT verified, whatever the check itself printed. Tell the user so, with the reason. If the user did not limit the attempts and budget is left, another correction: taskrail_do with task_id and `instructions` that name what is still wrong. "
                    "Never change the check and do not do the work without TaskRail unless the user agrees.")
    return "\n".join(said), code != 0


def run_tool(tool_name: str, arguments: dict) -> dict:
    if tool_name == "taskrail_do":
        try:
            text, wrong = do_task(arguments)
        except subprocess.TimeoutExpired:
            text, wrong = f"taskrail_do was stopped after {tool_timeout():g}s (TASKRAIL_MCP_TOOL_TIMEOUT). taskrail_status shows how far it came.", True
        except (SystemExit, OSError) as exc:
            text, wrong = str(exc), True
        return {"content": [{"type": "text", "text": text}], "isError": wrong}
    if tool_name == "taskrail_permission":
        try:
            return {"content": [{"type": "text", "text": permission(arguments)}], "isError": False}
        except (SystemExit, OSError) as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    cli_args = build_cli_args(tool_name, arguments)
    try:
        completed = run_cli(cli_args, tool_timeout())
    except subprocess.TimeoutExpired:
        return {"content": [{"type": "text", "text": f"{tool_name} was stopped after {tool_timeout():g}s (TASKRAIL_MCP_TOOL_TIMEOUT)."}], "isError": True}
    chunks = []
    if completed.stdout:
        chunks.append("stdout:\n" + completed.stdout.rstrip("\n"))
    if completed.stderr:
        chunks.append("stderr:\n" + completed.stderr.rstrip("\n"))
    if not chunks:
        chunks.append(f"Command exited with code {completed.returncode} and produced no output.")
    if tool_name == "taskrail_new" and completed.returncode == 0:
        chunks.append("next: taskrail_context without arguments, then taskrail_run with dry=false and adapter=\"shell\". " + approved_worker())
    if tool_name == "taskrail_run" and arguments.get("dry", True) is False:
        if "\nRun run-" in "\n" + completed.stdout:
            chunks.append("next: call taskrail_proof. It runs the acceptance check here; only its verdict counts, also after a correction.")
        elif re.search(r"^(Run refused|Run deferred|Not authorized)", completed.stdout + "\n" + completed.stderr, re.M):
            chunks.append("next: no worker was started, so there is nothing new to check. The reason is above: follow it, and tell the user. Do not work around it and do not do the work without TaskRail unless the user agrees.")
        else:
            chunks.append("next: this run did not end normally; the reason is above. taskrail_status shows whether a worker ran and what to do.")
    if tool_name == "taskrail_proof" and "\nVerification: failed" in "\n" + completed.stdout:
        chunks.append("next: to correct it, call taskrail_run again on this same task (dry=false), then taskrail_proof. Put in the worker's instructions, or in the file an approved command reads: the "
                      "user's whole requirement, every failure above, and this: many checks stop at their first failure, so fix the same kind of problem "
                      "for every similar input, not only the one named, and keep what already works. " + approved_worker() + " If the budget is used up or the user limited the attempts, stop and report the failure.")
    if tool_name == "taskrail_proof" and "\nVerification: verified" in "\n" + completed.stdout:
        chunks.append("next: tell the user in plain words what was changed; that the check they or you wrote (say who) passed when TaskRail ran it; that "
                      "nothing beyond that check was verified; what failed on the way; the worker tokens used and any run whose cost is unknown. "
                      "Approval by a person is still open; it matters only before merging or publishing.")
    return {
        "content": [{"type": "text", "text": "\n\n".join(chunks)}],
        "isError": completed.returncode != 0,
    }


def approved_worker(short: bool = False) -> str:
    """What the user permitted for this project, as text for the agent. The text only informs: taskrail.authorization decides.
    short: for taskrail_do, which gives the worker the folder, the files and the check itself."""
    from . import authorization
    try:
        from .cli import active_task_id
        task_id = active_task_id(Path(WORKDIR))
    except (SystemExit, OSError, ValueError):
        task_id = None
    try:
        found = authorization.sources(WORKDIR, task_id)[0]
    except SystemExit as exc:
        return (f"{exc}. Until then TaskRail starts no worker and no check for you; do not do the work without TaskRail unless the user agrees. "
                + ("taskrail_do asks the user for everything at once, as a numbered list." if short else "After taskrail_new, taskrail_permission asks the user for everything at once, as a numbered list."))
    rec = {"worker": next((s["worker"] for s in found if s["worker"]), None), **{k: list(dict.fromkeys(c for s in found for c in s[k])) for k in ("commands", "checks")},
           **{k: max(s[k] for s in found) for k in ("max_tokens", "max_minutes")}}
    if short:
        return ((f"The user approved a worker agent{' and' if rec['commands'] else ''}" if rec["worker"] else "The user approved") if rec["worker"] or rec["commands"] else "No worker is approved") + (
            " these worker commands (pass one as `command`, exact text; if it reads its task from a file, write the whole requirement there first): " + "; ".join(rec["commands"]) if rec["commands"] else ""
        ) + f". Approved checks: {'; '.join(rec['checks']) or 'none'}. At most {rec['max_tokens']} tokens and {rec['max_minutes']:g} minutes per task."
    parts = []
    if rec["worker"]:
        parts.append("The user approved a worker agent: for a task the user gave you, call taskrail_run with dry=false, adapter=\"shell\" and `instructions` "
                     "(plain text, no `command`) without asking again. The worker does not see this conversation: put into the instructions the full path "
                     f"{os.path.realpath(WORKDIR)}, the file to change, the user's whole requirement and the check command to read and satisfy, and tell it to edit "
                     "files itself and not to use TaskRail.")
    if rec["commands"]:
        parts.append(("" if rec["worker"] else "No worker agent is approved, so `instructions` would be refused. ")
                     + "To start an approved worker command, call taskrail_run with dry=false, adapter=\"shell\" and `command` set to exactly its text, without `instructions` and "
                     "without asking again. It gets nothing from this conversation: if it reads its task from a file, write the whole requirement into that file in this project folder before every start, and that the worker must do the work itself and not use TaskRail; if you cannot write there, tell the user. "
                     "Approved worker commands (exact text): " + "; ".join(rec["commands"]) + ".")
    parts.append("Approved checks (exact text): " + ("; ".join(rec["checks"]) or "none") + ".")
    parts.append(f"Limits per task: {rec['max_tokens']} tokens, {rec['max_minutes']:g} minutes. TaskRail refuses anything else. If the task needs more, call "
                 "taskrail_permission once: it asks the user with a numbered list. Never run `taskrail authorize` yourself.")
    return " ".join(parts)


def wrapper() -> str:
    return " ".join(f'"{p}"' if " " in p else p for p in (sys.executable.replace("\\", "/"), "-m", "taskrail.usage_wrap"))


def server_instructions() -> str:
    """What a client must know before its first call. OpenClaw repeats this text with every tool it describes, so it stays short."""
    return (
        "TaskRail gives a job to a separate worker on this server's machine, in this server's project folder, with limits, and runs the acceptance check itself. "
        "Your own shell and file tools may be in a sandbox that cannot see that folder: a file missing there proves nothing. Do not start the worker or the check yourself. "
        "Say in one sentence what you will do, the limits and the check, then call taskrail_do once: it does every step. The single tools are for special cases. "
        "Only TaskRail's verdict counts. Never change the check to make it pass. Only a person can approve, a worker or check too: in the client's own prompt or in a terminal; "
        "a no you hear in the chat: record it with taskrail_permission (request, refuse) before anything starts. Tokens of the approved agent are counted; another command's only if it reports them "
        f"(the user can approve it as `{wrapper()} --format openclaw|codex|claude -- COMMAND`). " + approved_worker(short=True)
    )


def handle_request(message: dict) -> dict | None:
    method = message["method"]
    params = require_object(message.get("params"), "params")
    if method == "initialize":
        global CLIENT_ASKS
        can = require_object(params.get("capabilities"), "capabilities").get("elicitation")
        # {} or {"form": {}}: it can show a form. A client of an earlier protocol version cannot.
        CLIENT_ASKS = isinstance(can, dict) and (not can or "form" in can) and params.get("protocolVersion") == PROTOCOL_VERSION
        # MCP lifecycle: if the client's requested version is supported, answer with it; otherwise answer with the newest one
        # we support and let the client decide whether to continue or disconnect.
        asked = params.get("protocolVersion")
        # a client that omits the field is out of spec; be liberal and answer with our newest
        return {
            "protocolVersion": asked if asked in SUPPORTED_VERSIONS else PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
            "instructions": server_instructions(),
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
    while True:
        raw_line = WAITING.popleft() if WAITING else sys.stdin.readline()
        if not raw_line:
            break
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except (ValueError, RecursionError) as exc:  # also a number too long to parse, or absurd nesting: answer, never exit
            emit_error(None, -32700, f"Parse error: {getattr(exc, 'msg', type(exc).__name__)}")
            continue

        request_id = message.get("id") if isinstance(message, dict) else None
        if isinstance(message, dict) and "method" not in message and str(request_id).startswith("taskrail-"):
            continue  # a late answer to a question that is no longer open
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
