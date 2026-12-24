"""The trust boundary between TaskRail's own authority and the code it launches (stdlib only).

TaskRail holds three kinds of authority: it VERIFIES (runs the frozen contract and signs the record), a human APPROVES
(signs an approval), and it may hold provider credentials. Everything TaskRail launches is on the other side of that
boundary: workers, acceptance checks (they execute files the worker wrote), model-chosen tool commands, notification
hooks, and even `git` inside the workspace (the worker can write its configuration).

This module is the one place that decides what a launched process inherits:

  child_env(role)       the environment for a launched process. Signing credentials are ALWAYS removed, for every role.
                        Secret-looking variables are removed for model-chosen commands (role "tool") and, when the owner
                        sets TASKRAIL_SCRUB_ENV=1, for every role. TASKRAIL_ENV_KEEP=NAME,NAME exempts names.
  context()             the role this process was launched under (None: an ordinary shell).
  require_authority()   refuses a human or verifier decision when context() is set.

What this is and is not. Removing the signing key from the child's environment stops the key from being handed over, and
stops it from leaking into logs and provider requests. The context marker stops an honest or careless agent from
approving its own work. Neither is isolation: a process running as the SAME OS user as the verifier can clear the marker,
read the verifier's files, and on some systems read its environment. Protection against a hostile worker needs a
different OS identity (or a container) for the worker, and a key the worker's identity cannot read.
See docs/TRUST_BOUNDARY.md.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys

CONTEXT_VAR = "TASKRAIL_CONTEXT"
ROLES = ("worker", "check", "tool", "hook", "mcp")

# Authority that must never cross the boundary. The seal directory is not a secret, but a launched process has no
# business writing seals, so it is removed with the key.
SIGNING_VARS = ("TASKRAIL_SEAL_KEY", "TASKRAIL_SEAL_KEY_FILE", "TASKRAIL_SEAL_DIR")

# Names that look like credentials (the same rule subscription lanes have always used; routing.py imports it).
SECRET_NAME = re.compile(r"(API_?KEY|ACCESS_?KEY|SECRET|TOKEN|PASSWORD|CREDENTIALS)$", re.I)

_SCRUB_BY_DEFAULT = {"tool"}  # commands chosen by a model: their output goes back to the provider and into run logs


def _names(value: str | None) -> set[str]:
    return {n.strip().upper() for n in (value or "").replace(";", ",").split(",") if n.strip()}


_CWD_VAR, _CWD_MARK = "NoDefaultCurrentDirectoryInExePath", "taskrail"


def ignore_current_directory_for_programs() -> None:
    """Windows looks for a program named without a path in the current directory first, so a `git.exe` left in the workspace would run in
    place of the real one, with TaskRail's own environment. This variable turns that lookup off for this process (subprocess and
    shutil.which both honour it). child_env removes it again: what a worker's or check's own shell looks up stays as it was."""
    if os.name == "nt":
        os.environ.setdefault(_CWD_VAR, _CWD_MARK)


def which(name: str) -> str | None:
    """shutil.which without the current directory on Windows. Python before 3.12 ignores the variable above and returns ".\\name"."""
    found = shutil.which(name)
    if os.name != "nt" or not found or os.path.dirname(name) or not found.startswith((".\\", "./")):
        return found
    exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    names = [name] if any(name.lower().endswith(e.lower()) for e in exts) else [name + e for e in exts]
    for d in os.environ.get("PATH", "").split(os.pathsep):
        for n in names:
            if os.path.isabs(d) and os.path.isfile(os.path.join(d, n)):
                return os.path.join(d, n)
    return None


# the file npm's cmd-shim writes for a Node.js script, except its last line, which starts the script
_NPM_LINES = ["@echo off", "goto start", ":find_dp0", "set dp0=%~dp0", "exit /b", ":start", "setlocal", "call :find_dp0", 'if exist "%dp0%\\node.exe" (',
              'set "_prog=%dp0%\\node.exe"', ") else (", 'set "_prog=node"', "set pathext=%pathext:;.js;=;%", ")"]
_NPM_START = re.compile(r'endLocal & goto #_undefined_# 2>NUL \|\| title %COMSPEC% & "%_prog%"\s+"%dp0%\\([^"%]+\.[cm]?js)"\s+%\*', re.I)


def without_shim(argv: list[str]) -> list[str]:
    """Windows: npm installs a CLI as a .cmd file that starts node with one script. cmd.exe reads that file and interprets the arguments:
    a line break ends the command and & | > " % act. Return node and the script instead, so that every argument arrives as it was given.
    Only a file that npm wrote, line for line and without options for node, is replaced; anything else is returned unchanged."""
    if os.name != "nt" or not argv or not argv[0].lower().endswith((".cmd", ".bat")):
        return argv
    shim = os.path.abspath(argv[0])
    try:
        with open(shim, encoding="utf-8", errors="replace") as f:
            lines = [x.strip() for x in f.read(20_000).splitlines() if x.strip()]
    except OSError:
        return argv
    start = _NPM_START.fullmatch(lines[-1]) if lines else None
    if not start or [x.lower() for x in lines[:-1]] != _NPM_LINES:
        return argv
    here = os.path.dirname(shim)
    script = os.path.normpath(os.path.join(here, start[1]))
    node = os.path.join(here, "node.exe")
    node = node if os.path.isfile(node) else which("node") or ""
    if not os.path.isfile(script) or not node.lower().endswith(".exe"):
        return argv
    return [os.path.abspath(node), script, *argv[1:]]


class BatchArgument(OSError):
    """An argument that cmd.exe would interpret, for a program that is a .cmd or .bat file. Nothing was started."""


_BATCH_TARGET = re.compile(r'(?:%dp0%|%~dp0)\\?([^"%\r\n]+?\.(?:[cm]?js|exe))"', re.I)


def check_batch_arguments(argv, strict: int | None = None) -> None:
    """Windows runs a .cmd or .bat file with cmd.exe, which reads the arguments as part of a command line: C:\\work\\A&B would end the command at
    the & and start `B`. Refuse such a call. Arguments cmd.exe leaves alone, also `A & B` (quoted because of its spaces), are not affected.
    strict: the index of an argument that may hold none of these characters, quoted or not (a batch file can take the quotes off)."""
    if os.name != "nt" or isinstance(argv, str) or not argv or not str(argv[0]).lower().endswith((".cmd", ".bat")):
        return
    quoted = False  # cmd.exe's own view: every " switches, \" too
    for i, arg in enumerate(map(str, argv)):
        for c in subprocess.list2cmdline([arg]) + " ":
            if i == strict and (c in "&|<>^" or (c == '"' and c in arg)):
                break
            if c == '"':
                quoted = not quoted
            elif c in "%!\r\n" or (not quoted and (c in "&|<>^" or (i and c in "()"))):
                break
        else:
            if not quoted:
                continue
            c = '"'
        raise BatchArgument(f"Nothing was started: {argv[0]} is a batch file, and cmd.exe would interpret the character {c!r} in the argument {arg[:120]!r}. "
                            f"Name the program itself in place of the batch file: {_direct_program(str(argv[0]))}")


def _direct_program(batch: str) -> str:
    """For the message only: what the batch file seems to start."""
    here = os.path.dirname(os.path.abspath(batch))
    try:
        with open(batch, encoding="utf-8", errors="replace") as f:
            found = [os.path.normpath(os.path.join(here, x)) for x in _BATCH_TARGET.findall(f.read(20_000))]
    except OSError:
        found = []
    found = [x for x in dict.fromkeys(found) if os.path.isfile(x) and os.path.basename(x).lower() != "node.exe"]
    if len(found) != 1:
        return "its .exe, or node.exe followed by the .js file it starts."
    return f'"{found[0]}"' if found[0].lower().endswith(".exe") else f'"{which("node") or "node.exe"}" "{found[0]}"'


def launchable(argv: list[str]) -> list[str]:
    """The argv to start: npm's own files replaced by node and the script; BatchArgument when cmd.exe would still change an argument."""
    argv = without_shim(argv)
    check_batch_arguments(argv)
    return argv


def printable_output() -> None:
    """A folder or goal may hold characters the output's encoding lacks (Windows: the ANSI code page, whenever the output is a pipe or a file).
    Print those as \\uXXXX instead of stopping with UnicodeEncodeError in the middle of a command."""
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "errors", None) == "strict" and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")


def is_signing_var(name: str) -> bool:
    return name.upper() in SIGNING_VARS


def child_env(role: str, base: dict[str, str] | None = None, *, scrub_secrets: bool | None = None,
              keep: tuple[str, ...] | list[str] | set[str] = (), extra: dict[str, str] | None = None,
              scrub_names: tuple[str, ...] | list[str] | set[str] = ()) -> dict[str, str]:
    """Environment for a process TaskRail launches as `role`.

    base            the environment to start from (default: this process's).
    scrub_secrets   True/False forces the secret-name scrub; None uses the role default and TASKRAIL_SCRUB_ENV.
    keep            names exempt from the secret scrub (added to TASKRAIL_ENV_KEEP). Signing variables are never kept.
    extra           variables to set after scrubbing (never signing variables).
    scrub_names     names ALWAYS removed, whatever they are called and even if exempted: the provider key variable a
                    router account is configured with (`api_key_env` may be any name, not only *_API_KEY).
    """
    if role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    src = dict(os.environ if base is None else base)
    owner = os.environ if base is None else base
    if scrub_secrets is None:
        scrub_secrets = role in _SCRUB_BY_DEFAULT or str(owner.get("TASKRAIL_SCRUB_ENV", "")).strip().lower() in ("1", "true", "yes", "all")
    exempt = _names(owner.get("TASKRAIL_ENV_KEEP")) | {str(k).upper() for k in keep}
    always = {str(n).upper() for n in scrub_names if n}
    env = {}
    for k, v in src.items():
        if is_signing_var(k) or k.upper() in always or (k.upper() == _CWD_VAR.upper() and v == _CWD_MARK):
            continue
        if scrub_secrets and SECRET_NAME.search(k) and k.upper() not in exempt:
            continue
        env[k] = v
    for k, v in (extra or {}).items():
        if not is_signing_var(k):
            env[k] = str(v)
    env[CONTEXT_VAR] = role
    return env


def shell_scrub(scrub_names: tuple[str, ...] | list[str] | set[str] = ()) -> str:
    """Bash that removes, inside a login shell, what child_env("tool", ...) already removed from its environment: the user's shell
    profile may have set it again. If a variable cannot be removed (the profile made it read-only), the command does not run."""
    def names(found):
        return "|".join(sorted(str(n) for n in found if n and re.fullmatch(r"[A-Za-z_]\w*", str(n), re.A))) or "-"  # "-" matches no name
    always, kept = names({*SIGNING_VARS, "BASH_ENV", *scrub_names}), names(_names(os.environ.get("TASKRAIL_ENV_KEEP")))  # BASH_ENV: a file every bash started later would read
    # The names are chosen in a subshell, so that the command keeps the profile's own IFS, shell options and variables.
    # Its last line proves that it ran to the end; without it the command does not run.
    return ("eval \"$(shopt -s nocasematch; __tr_n=$(compgen -v) || exit; while IFS= read -r __tr_v; do "
            f"if [[ $__tr_v =~ ^({always})$ ]] || {{ [[ $__tr_v =~ {SECRET_NAME.pattern} ]] && ! [[ $__tr_v =~ ^({kept})$ ]]; }}; then "
            "echo \"unset -v $__tr_v 2>/dev/null || { echo 'TaskRail: your shell profile makes $__tr_v read-only, so it cannot be kept from this command; nothing was run' >&2; exit 126; }\"; "
            "fi; done <<< \"$__tr_n\"; echo \"__tr_ok=$$\")\"; "
            "[[ $__tr_ok == $$ ]] || { echo 'TaskRail: the variables of your shell profile could not be checked; nothing was run' >&2; exit 126; }; unset -v __tr_ok; ")


def context() -> str | None:
    """The role this process (or an ancestor) was launched under by TaskRail, or None in an ordinary shell."""
    return (os.environ.get(CONTEXT_VAR) or "").strip() or None


def require_authority(action: str) -> None:
    """Refuse a human or verifier decision inside a launched context. A guard against accidents and honest agents:
    a process that clears the marker is stopped only by signed approvals and OS-level separation."""
    ctx = context()
    if ctx:
        raise SystemExit(
            f"Refused: `{action}` is a human or verifier decision, and this command is running inside a TaskRail "
            f"{ctx} context ({CONTEXT_VAR}={ctx}). Run it yourself, from your own shell, outside the worker's process tree. "
            "(This refusal guards against accidents; it is not isolation. See docs/TRUST_BOUNDARY.md.)")
