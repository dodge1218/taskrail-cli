"""`taskrail setup-openclaw`: one command from an installed TaskRail to a working /taskrail in OpenClaw.

Standard library only. Never uses a shell string. It asks OpenClaw itself to register the MCP server (a small program
OpenClaw starts to give its agent extra tools), copies the skill, and checks the server works. It does not approve tool
calls, change provider logins or touch the sandbox settings.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from taskrail import authorization, boundary
from taskrail.authorization import ask

SERVER_NAME = "taskrail"
# sha256 of the skill files earlier versions of this command installed (line ends as \n): an unchanged copy is brought up to date
EARLIER_SKILLS = {
    "1d22c3f7da624b6e4e94e5fecdf39ef61af5ae0f9c3f32c2f032277121199f38", "30c5f143de8c6a7fb31c365ae786f7579384c47a154fcce2d06f6d52c34227d0",
    "76e197a54f34c9e95ec6c436036ef3228449b5cd93e06e088926be267cb407a8", "9a6f375d73d47ca35c08e10bc6506d345be44c3fef9305901bec936438ff8478",
    "cf1b8bec89b341f54fba9a43cc6fe876cf6099810bc6e0a0276aa610541a810a", "e0720e87eeb4db7fddaaa752ef2f5a22bf04e4e80d942efbb9a6497f13f549fa",
    "fb58942de2a0f4146e47c4677f1e871d07da25adbcc8917fa89e96742ff9d602"}
SKILL_SOURCE = Path(__file__).resolve().parent / "data" / "openclaw_skill" / "SKILL.md"
EXAMPLE = ("Use TaskRail: add input validation to parse_order. Budget 50,000 tokens and 10 minutes. "
           "Acceptance: python -m pytest -q tests/test_orders.py. Then make the proof and tell me the verdict.")


def add_arguments(p) -> None:
    p.add_argument("--project", required=True, help="The folder TaskRail may work in (its state goes in <project>/.taskrail).")
    p.add_argument("--agent", default=None, help="OpenClaw agent id whose workspace gets the skill (default: the default agent).")
    p.add_argument("--openclaw", default="openclaw", help='How to start OpenClaw, e.g. "openclaw --profile work" (default: openclaw).')
    p.add_argument("--workspace", default=None, help="Agent workspace folder, if it cannot be read from OpenClaw (default ~/.openclaw/workspace).")
    p.add_argument("--ask-before-worker", action="store_true", help="Let the agent ask in the chat before it starts any worker.")
    p.add_argument("--worker-model", default=None, metavar="MODEL", help="Model for the worker, as OpenClaw names it (provider/model). Your chat keeps its own model. "
                   "A cheaper model can save money; TaskRail's check decides whether its work counts. Default: the agent's own model.")
    p.add_argument("--check", action="append", default=[], help="A check command the agent may run, exactly as you will name it in your tasks. Can be repeated.")
    p.add_argument("--verify", action="store_true", help="Change nothing; report whether OpenClaw really uses TaskRail for this project.")
    p.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")


def split_command(text: str) -> list[str]:
    parts = shlex.split(text, posix=(os.name != "nt"))
    return [x[1:-1] if len(x) > 1 and x[0] == x[-1] and x[0] in "\"'" else x for x in parts]


def mcp_executable() -> str | None:
    """Absolute path of this install's taskrail-mcp."""
    name = "taskrail-mcp.exe" if os.name == "nt" else "taskrail-mcp"
    cand = Path(sys.executable).absolute().parent / name  # not resolve(): a venv python is a link to the system one
    if cand.is_file():
        return str(cand)
    found = boundary.which("taskrail-mcp")
    return str(Path(found).absolute()) if found else None


def _run(cmd: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        boundary.check_batch_arguments(cmd)
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, "", str(exc)
    return r.returncode, r.stdout or "", r.stderr or ""


def join_command(parts: list[str]) -> str:
    return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


# Where TaskRail and OpenClaw keep their files, when the user moved them with these variables. OpenClaw starts a tool server with a short
# list of standard variables only; without these the server would look for the permission, and the worker for its OpenClaw, in the usual place.
LOCATIONS = ("TASKRAIL_AUTH_DIR", "TASKRAIL_HOME", "OPENCLAW_HOME", "OPENCLAW_STATE_DIR", "OPENCLAW_CONFIG_PATH")
MARK = "TASKRAIL_LOCATIONS_"


def locations() -> dict[str, str]:
    return {k: os.path.abspath(Path(os.environ[k]).expanduser()) for k in LOCATIONS if (os.environ.get(k) or "").strip()}


def server_env() -> dict[str, str]:
    """What the server is registered with. OpenClaw shows the names of variables but hides their values, so one name carries a digest of the
    folders: it shows later whether the registration still fits."""
    env = locations()
    if env:
        env[MARK + hashlib.sha256(json.dumps(sorted((k, _norm(v)) for k, v in env.items())).encode("utf-8")).hexdigest()[:12].upper()] = "1"
    return env


CALL_SECONDS = 960  # a little more than mcp_server.TOOL_TIMEOUT_S, so TaskRail stops a hung worker first and can say so


def registered_state(oc: list[str], exe: str, project: str) -> str:
    """'absent', 'same' or 'different' for the server named taskrail."""
    rc, out, err = _run(oc + ["mcp", "show", SERVER_NAME])
    if rc != 0:
        return "absent"
    try:
        data = json.loads(out[max(out.find("{"), 0):])  # OpenClaw prints a line of text before the JSON
        if isinstance(data.get("server"), dict):
            data = data["server"]
        cmd, cwd = data.get("command"), data.get("cwd")
        if cmd is not None and cwd is not None:
            env = data.get("env") if isinstance(data.get("env"), dict) else {}
            ours = {k for k in env if k in LOCATIONS or k.startswith(MARK)}
            return "same" if ours == set(server_env()) and _norm(str(cmd)) == _norm(exe) and _norm(str(cwd)) == _norm(project) else "different"
    except (ValueError, AttributeError):
        pass
    return "different"  # also when the answer cannot be read


def find_workspace(oc: list[str], agent: str | None, override: str | None) -> Path:
    if override:
        return Path(override).expanduser()
    keys = ([f"agents.entries.{agent}.workspace"] if agent else []) + ["agents.defaults.workspace"]
    for key in keys:
        rc, out, _ = _run(oc + ["config", "get", key], timeout=30)
        val = out.strip().strip("\"'")
        if rc == 0 and val and "\n" not in val and not val.lower().startswith(("undefined", "null", "none")):
            return Path(val).expanduser()
    return Path.home() / ".openclaw" / "workspace"


def remove_folder(path: str, seconds: float = 5.0) -> None:
    """Windows refuses to delete the working folder of a program that is still ending, so try for a moment. Never raises."""
    end = time.monotonic() + seconds
    while True:
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.exists(path) or time.monotonic() > end:
            return
        time.sleep(0.1)


def self_check(argv: list[str]) -> tuple[bool, str]:
    """Speak MCP to the server in a temporary project (same steps as integrations/openclaw/smoke_test.py). Leaves nothing behind."""
    base = tempfile.mkdtemp(prefix="taskrail-selfcheck-")
    try:
        return _self_check(argv, base)
    finally:
        remove_folder(base)


def _self_check(argv: list[str], base: str) -> tuple[bool, str]:
    proj, auth = os.path.join(base, "project"), os.path.join(base, "auth")  # auth: a permission for this test only
    os.mkdir(proj)
    check_line = " ".join(f'"{c}"' if " " in c else c for c in
                          [sys.executable, "-c", "import pathlib,sys; sys.exit(0 if pathlib.Path('hello.txt').read_text().strip()=='hi' else 1)"])
    worker = f'"{sys.executable}" -c "open(\'hello.txt\',\'w\').write(\'hi\\n\')"'
    saved = os.environ.get("TASKRAIL_AUTH_DIR")
    os.environ["TASKRAIL_AUTH_DIR"] = auth
    try:
        authorization.grant(proj, commands=[worker], checks=[check_line])
    finally:
        os.environ.pop("TASKRAIL_AUTH_DIR") if saved is None else os.environ.__setitem__("TASKRAIL_AUTH_DIR", saved)
    try:
        p = subprocess.Popen(argv, cwd=proj, env={**os.environ, "TASKRAIL_AUTH_DIR": auth}, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    except OSError as exc:
        return False, f"could not start taskrail-mcp: {exc}"
    timer = threading.Timer(90, p.kill)
    timer.start()
    n = 0

    def call(method, params=None):
        nonlocal n
        n += 1
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params or {}}) + "\n")
        p.stdin.flush()
        line = p.stdout.readline()
        if not line:
            raise RuntimeError(f"{method}: server closed")
        msg = json.loads(line)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg["result"]

    def tool(name, args=None):
        r = call("tools/call", {"name": name, "arguments": args or {}})
        return r, r["content"][0]["text"]

    try:
        call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "setup-openclaw", "version": "1"}})
        names = {t["name"] for t in call("tools/list")["tools"]}
        if {"taskrail_approve", "approve"} & names:
            return False, "approval tool is exposed over MCP"
        tool("taskrail_init")
        r, _ = tool("taskrail_new", {"goal": "write hi to hello.txt", "check_command": [check_line],
                                     "max_tokens": 5000, "max_minutes": 1})
        if r["isError"]:
            return False, "could not create a task"
        tool("taskrail_context", {"repo": "."})
        r, text = tool("taskrail_run", {"dry": False, "adapter": "shell", "command": worker + " "})
        if not r["isError"] or "Not authorized" not in text:
            return False, "a worker command that was not approved was started"
        r, _ = tool("taskrail_run", {"dry": False, "adapter": "shell", "command": worker})
        if r["isError"]:
            return False, "the test worker did not run"
        r, text = tool("taskrail_proof", {"check_acceptance": True})
        if r["isError"] or "Verification: verified" not in text:
            return False, "TaskRail's own acceptance check did not pass"
        return True, "verified"
    except (RuntimeError, ValueError, OSError, KeyError) as exc:
        return False, str(exc)
    finally:
        timer.cancel()
        try:
            p.stdin.close()
            p.wait(timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait()
        p.stdout.close()


def verify_setup(oc, exe, project, skill_dir, selfcheck, say) -> int:
    """Read-only: is TaskRail really connected? Without it an agent may do the work alone and nothing in TaskRail can notice."""
    state = registered_state(oc, exe, project)
    dest = skill_dir / "SKILL.md"
    rows = [("OpenClaw starts this TaskRail for this project", state == "same", {"absent": "not registered", "different": "registered with other settings"}.get(state, "")),
            ("the /taskrail skill is installed", dest.is_file(), str(dest))]
    try:
        rec = authorization.load(project)
        rows.append(("you are asked before every start of a worker", True, "") if authorization.stored(project)[0].get("ask_each") and not (rec["worker"] or rec["commands"])
                    else ("a worker is allowed", bool(rec["worker"] or rec["commands"]), "taskrail authorize --worker"))
        rows.append(("a check is allowed", bool(rec["checks"]), 'taskrail authorize --check "..."'))
    except SystemExit as exc:
        rows.append(("a worker and a check are allowed", False, str(exc)))
    ok, why = selfcheck([exe])
    rows.append(("TaskRail works (test task, no model)", ok, why))
    for name, good, note in rows:
        say(f"[{'ok' if good else 'NO'}] {name}" + ("" if good else f": {note}"))
    good = all(r[1] for r in rows)
    say("Ready." if good else "NOT ready: until every line is ok, an agent may answer without TaskRail, and then nothing was verified by TaskRail.")
    return 0 if good else 1


def run(args, selfcheck=self_check, interactive=None) -> int:
    say = print
    oc = split_command(args.openclaw)
    found = boundary.which(oc[0]) if oc else None
    if not found:
        say(f"OpenClaw was not found (looked for '{oc[0] if oc else ''}'). Install OpenClaw first, or pass its full path with "
            '--openclaw "C:\\path\\to\\openclaw", then run this command again. Nothing was changed.')
        return 1
    oc = boundary.without_shim([found, *oc[1:]])
    project = Path(args.project).expanduser()
    if not project.is_dir():
        say(f"The project folder '{args.project}' does not exist. Create it or pass the folder of your real project with --project. Nothing was changed.")
        return 1
    project = str(project.resolve())
    try:
        authorization.not_from_project(project, split_command(args.openclaw)[0], found)
    except SystemExit as exc:
        say(str(exc))
        return 1
    exe = mcp_executable()
    if not exe:
        say("Could not find this install's taskrail-mcp program. Reinstall with: pip install . (inside the TaskRail folder). Nothing was changed.")
        return 1
    add = [*oc, "mcp", "add", SERVER_NAME, "--command", exe, "--cwd", project, *(x for k, v in server_env().items() for x in ("--env", f"{k}={v}"))]
    try:
        boundary.check_batch_arguments(add)
    except boundary.BatchArgument as exc:
        say(f"{exc}\nPass it like this: --openclaw '<program> <script>'. Nothing was changed.")
        return 1
    model = getattr(args, "worker_model", None)
    if model is not None and not re.fullmatch(r"[A-Za-z0-9][\w.:/@+-]*", model):
        say("--worker-model takes one model name as OpenClaw shows it, for example provider/model. Nothing was changed.")
        return 1
    if model and args.ask_before_worker:
        say("--worker-model belongs to the worker you allow here, so it does not go with --ask-before-worker. Nothing was changed.")
        return 1
    own_agent = [*oc, "agent", "--agent", args.agent or "main", *(["--model", model] if model else []), "--json"]
    worker_argv = None if args.ask_before_worker else own_agent
    worker = join_command(worker_argv) if worker_argv else ""
    workspace = find_workspace(oc, args.agent, args.workspace)
    skill_dir = workspace / "skills" / SERVER_NAME

    if args.verify:
        return verify_setup(oc, exe, project, skill_dir, selfcheck, say)
    old, more, before = authorization.previous(project)
    kept = [] if args.ask_before_worker else old["commands"]
    checks = list(dict.fromkeys(old["checks"] + args.check))

    say("TaskRail will set up OpenClaw as follows.\n")
    say(f"  1. Register a tool server (an MCP server: a small program OpenClaw starts to give its agent extra tools) named '{SERVER_NAME}':")
    say(f"       {exe}")
    say(f"     OpenClaw waits up to {CALL_SECONDS // 60} minutes for one call of this server, because a worker runs inside it.")
    say(f"     TaskRail may work only in this folder: {project}  (its records go in {project}{os.sep}.taskrail)")
    for k, v in locations().items():
        say(f"     It gets your setting {k}={v}")
    say(f"  2. Copy the TaskRail skill (instructions for the agent) to: {skill_dir}")
    if worker:
        say("  3. Allow TaskRail to start your own OpenClaw agent as the worker, without asking each time, for tasks you give it:")
        say(f"       {worker} -m <instructions for the task>")
        if model:
            say(f"     The worker uses the model {model}; your chat keeps its own. OpenClaw must know this model and allow it for the agent.")
        say("     It uses your model account, inside the token and time limit of each task. ")
        say(f"     The permission is for this project, at most {old['max_tokens']} tokens and {old['max_minutes']:g} minutes per task, and ends after {authorization.DEFAULT_DAYS} days.")
        say("     TaskRail refuses every other worker command. Your OpenClaw agent keeps the rights it has in OpenClaw; this is no sandbox.")
        say("     Withdraw it at any time, in the project folder: taskrail authorize --revoke")
        say("     To be asked every time instead, add --ask-before-worker.")
    else:
        say("  3. Allow no worker now. TaskRail refuses a worker until you allow it. The agent asks you with a numbered list before every start, and your yes")
        say("     holds for one start. Only you can answer, in your client's own prompt or in your terminal: taskrail authorize --request ID")
    for c in kept:
        say(f"     Allowed earlier and kept: {c}")
    for c in more.get("refused", []):
        if c not in args.check and not (worker and c == authorization.WORKER):
            say("     You said no to this earlier; it stays refused: " + ("the worker agent" if c == authorization.WORKER else c))
    say("     Checks the agent may run: " + ("; ".join(checks) if checks else "none yet. Name them with --check \"...\" here, or later with: taskrail authorize --check \"...\""))
    say("  4. Test the server in a temporary folder with no model and no network.\n")
    say("It does NOT approve other tool calls for you, change your provider logins, or weaken the sandbox. It never edits sandbox settings.\n")

    if not args.yes:
        tty = interactive if interactive is not None else (sys.stdin is not None and sys.stdin.isatty())
        if not tty:
            say("No terminal to ask in, so nothing was changed. Run it again with --yes to approve this plan.")
            return 2
        if ask("Continue? [y/N] ") not in ("y", "yes"):
            say("Nothing was changed.")
            return 1

    status = 0
    ok, why = selfcheck([exe])
    say(f"Self check: {'passed (TaskRail verified a test task itself)' if ok else 'FAILED - ' + why}")
    if not ok:
        say("Nothing was registered. Fix the install (pip install . in the TaskRail folder) and run this command again.")
        return 1

    state = registered_state(oc, exe, project)
    if state == "same":
        say(f"Server '{SERVER_NAME}' is already registered exactly like this. Left as is.")
    elif state == "different":
        say(f"A server named '{SERVER_NAME}' is already registered in OpenClaw with different settings, so it was NOT overwritten.")
        say(f"  See it:      {join_command(oc)} mcp show {SERVER_NAME}")
        say(f"  To replace:  {join_command(oc)} mcp unset {SERVER_NAME}   then run this command again.")
        return 1
    else:
        rc, out, err = _run(add, timeout=120)
        if rc != 0:
            say(f"OpenClaw refused to register the server (exit {rc}): {(err or out).strip()[:400]}")
            return 1
        say(f"Registered '{SERVER_NAME}' with OpenClaw.")
    # A worker runs inside one tool call. OpenClaw gives up on a tool call after 120 seconds unless this server has its own limit.
    rc, out, err = _run([*oc, "mcp", "configure", SERVER_NAME, "--timeout", str(CALL_SECONDS)], timeout=120)
    if rc:
        say(f"Note: OpenClaw did not accept a longer time limit for this server, so it may stop waiting for a worker after two minutes. The work goes on; taskrail status shows the result. ({(err or out).strip()[:200]})")

    named = {*args.check, *([authorization.WORKER] if worker_argv else [])}
    more["refused"] = [c for c in more.get("refused", []) if c not in named]
    more["ask_each"] = bool(args.ask_before_worker)
    if args.ask_before_worker:
        for a in more.get("answers", {}).values():
            if a["grant"]:  # an earlier yes to a worker ends too
                a["grant"].update(worker=None, commands=[])
    more["known_worker"] = boundary.without_shim([os.path.abspath(own_agent[0]), *own_agent[1:]])
    more["known_files"] = authorization._pins(project, more["known_worker"], every=True)
    with authorization.writing(project, before):
        authorization.grant(project, worker=worker_argv, commands=kept, checks=checks, max_tokens=old["max_tokens"], max_minutes=old["max_minutes"],
                            keep={k: v for k, v in old["files"].items() if k in (*kept, *checks) and k not in args.check}, more=more)
    say(f"Permission recorded at {authorization.path_for(project)}. See it with: taskrail authorize --show   Withdraw it with: taskrail authorize --revoke")

    src = SKILL_SOURCE.read_text(encoding="utf-8")
    dest = skill_dir / "SKILL.md"
    there = dest.read_text(encoding="utf-8", errors="replace") if dest.exists() else src
    if there != src and hashlib.sha256(there.encode("utf-8")).hexdigest() not in EARLIER_SKILLS:
        say(f"A different skill already exists at {dest}; it was NOT overwritten. Compare it with {SKILL_SOURCE} and copy if you want the new one.")
        status = 1
    else:
        skill_dir.mkdir(parents=True, exist_ok=True)
        dest.write_text(src, encoding="utf-8", newline="\n")
        say(f"Skill installed at {dest}")

    say("\nIf your agent runs in a sandbox, it also needs this in its OpenClaw config (not changed by this command; merge it into the agent's entry):")
    say('  { tools: { alsoAllow: ["taskrail__*"], sandbox: { tools: { alsoAllow: ["taskrail__*"] } } } }')
    say("If '/taskrail' does not show up, start a new session; if the skill is listed as excluded, add \"taskrail\" to that agent's skills allowlist.")
    say("\nDone. In OpenClaw, type  /taskrail  and then something like:")
    say(f'  "{EXAMPLE}"')
    return status
