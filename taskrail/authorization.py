"""Standing permission for an agent that reaches TaskRail through MCP: which worker and which checks it may start, in which project, until when.

Every command TaskRail launches for an MCP request passes require_command/require_check. No permission, a damaged or expired one, another
project, another program or a larger budget: refused, whatever the agent says. Only a person grants it (`taskrail authorize`, or the
plan of `taskrail setup-openclaw`); it is kept outside the project. Commands a person types in a terminal are not affected.

This decides what TaskRail starts. It is no sandbox: an authorized worker has all the rights of its own program, and any program
of the same OS user that can write files can also change the permission file. It gives no authority to approve or publish.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import shlex
import signal
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import boundary

VERSION = 1
WORKER = "\0worker"  # no command line can have this name
FIELDS = {"version", "project", "worker", "commands", "checks", "files", "max_tokens", "max_minutes", "expires"}
# Only written when used, so a record of an earlier TaskRail stays valid as it is, and an earlier TaskRail refuses a record it does not understand.
#   answers       {request id: what a person answered to a numbered request (consent.py), with the permission it gave, if any}
#   refused       worker, commands and checks the person said no to; kept to tell the agent. They are also taken out of every permission above
#   known_worker  the worker agent to name in a request while none is allowed
#   known_files   its recorded file contents: only this very program may be asked to end what it started
#   ask_each      every start of a worker needs its own answer
OPTIONAL = {"answers", "refused", "known_worker", "known_files", "ask_each"}
GRANT = ("worker", "commands", "checks", "files", "max_tokens", "max_minutes", "expires")
DEFAULT_DAYS, DEFAULT_MAX_TOKENS, DEFAULT_MAX_MINUTES = 90, 250_000, 45
HOW = "The user can allow it in their own terminal, in the project folder: "


def _dir() -> Path:
    return Path(os.environ.get("TASKRAIL_AUTH_DIR") or Path.home() / ".taskrail" / "authorizations")


def _project(root) -> str:
    return os.path.normcase(os.path.realpath(root))


def path_for(root) -> Path:
    return _dir() / (hashlib.sha256(_project(root).encode("utf-8")).hexdigest()[:32] + ".json")


def _digest(program) -> str:
    return hashlib.sha256(Path(program).read_bytes()).hexdigest()


def _pins(root, words, every=False) -> dict[str, str]:
    """Contents of the program and the script a command names, so that the same text cannot later start something else. Programs found
    through PATH, files a script loads by itself and later arguments (a check may name the files under work) are not covered."""
    out = {}
    for i, w in enumerate(words):
        try:
            f = Path(os.path.abspath(Path(root) / w))
            if f.is_file():
                out[str(f)] = _digest(f)
                if i and not every:
                    break
        except (OSError, ValueError):
            pass
    return out


def _words(command: str) -> list[str]:
    if os.name != "nt":  # as the shell reads it
        lex = shlex.shlex(command, posix=True, punctuation_chars=True)
        lex.whitespace_split, lex.commenters = True, ""
        try:
            return list(lex)
        except ValueError:
            pass
    return ["".join(m) for m in re.findall(r""""([^"]*)"|'([^']*)'|([^\s"';&|()<>]+)""", command)]


def python_argv(function: str, *args: str) -> list[str]:
    """Start this TaskRail's own code from a project folder. With `python -m`, a `taskrail` or `json.py` placed in the project would run instead."""
    code = f"import sys; sys.path.insert(0, sys.argv.pop(1)); from taskrail import {function.split('.')[0]} as m; sys.exit(m.{function.split('.')[1]}())"
    return [sys.executable, "-I", "-X", "utf8", "-c", code, str(Path(__file__).resolve().parents[1]), *args]


def _strings(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)


def grant(root, *, worker=None, commands=(), checks=(), days=DEFAULT_DAYS, max_tokens=DEFAULT_MAX_TOKENS, max_minutes=DEFAULT_MAX_MINUTES, keep=None, more=None, expires=None) -> dict:
    """Write the permission for one project, replacing an earlier one. worker: argv of an OpenClaw agent call, without the message.
    keep: recorded file contents of entries the person did not name again; they are not refreshed silently. more: the OPTIONAL fields to keep.
    expires: the exact end, in place of days."""
    if not (0 < days <= 3650 and max_tokens > 0 and 0 < max_minutes < math.inf):
        raise SystemExit("days, max tokens and max minutes must be greater than zero (at most 3650 days).")
    rec = {"version": VERSION, "project": _project(root), "worker": None, "files": {}, "commands": list(commands), "checks": list(checks),
           "max_tokens": int(max_tokens), "max_minutes": float(max_minutes), "expires": expires or time.time() + days * 86400}
    if worker:
        program = boundary.which(worker[0])
        if not program:
            raise SystemExit(f"Worker program not found: {worker[0]}")
        not_from_project(root, worker[0], program)
        rec["worker"] = boundary.without_shim([os.path.abspath(program), *worker[1:]])
        rec["files"][WORKER] = _pins(root, rec["worker"], every=True)
    for c in (*rec["commands"], *rec["checks"]):
        rec["files"][c] = _pins(root, _words(c))
    rec["files"].update({k: v for k, v in (keep or {}).items() if k in rec["files"]})
    rec.update({k: v for k, v in (more or {}).items() if k in OPTIONAL and v})
    write(root, rec)
    return rec


def not_from_project(root, name: str, program: str) -> None:
    """A name found through PATH (a "." or a project folder in it) must not become a file an agent can write. A path the user typed is their choice."""
    if not os.path.dirname(name) and _project(program).startswith(_project(root).rstrip(os.sep) + os.sep):
        raise SystemExit(f"'{name}' was found inside the project itself: {os.path.abspath(program)}. Nothing was changed. Give the full path of the program you mean.")


def write(root, rec: dict) -> None:
    p = path_for(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def load(root) -> dict:
    """The valid permission for every task of this project, or SystemExit with the reason."""
    return _read(root)[0]


def _read(root) -> tuple[dict, str]:
    rec, digest = stored(root)
    if time.time() >= rec["expires"]:
        raise SystemExit("Not authorized: the permission has expired. " + HOW + "taskrail authorize --help" if rec["worker"] or rec["commands"] or rec["checks"]
                         else "Not authorized: no permission is recorded for all tasks of this project. " + HOW + "taskrail authorize --help")
    return rec, digest


def _num(v) -> bool:
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0
    except OverflowError:  # an integer too large for a float
        return False


def _is_grant(g) -> bool:
    w = g.get("worker")
    return (isinstance(g.get("files"), dict) and all(isinstance(v, dict) for v in g["files"].values()) and _strings(g.get("commands")) and _strings(g.get("checks"))
            and _num(g.get("max_tokens")) and _num(g.get("max_minutes")) and _num(g.get("expires")) and (w is None or (_strings(w) and bool(w))))


def _is_answer(a) -> bool:
    if not isinstance(a, dict) or "grant" not in a or not isinstance(a.get("task"), str) or not isinstance(a.get("told"), dict) or not _num(a.get("at")):
        return False
    if not all(isinstance(v, list) and len(v) == 2 and isinstance(v[0], bool) and _num(v[1]) for v in a["told"].values()):
        return False
    if not all(isinstance(a.get(k), list) and all(type(n) is int for n in a[k]) for k in ("yes", "no")):
        return False
    g = a.get("grant")
    if isinstance(g, dict) and "max_usd" in g:  # only in a permission for every task: the largest dollar limit a task may have
        if not _num(g["max_usd"]):
            return False
        g = {k: v for k, v in g.items() if k != "max_usd"}
    return g is None or (isinstance(g, dict) and set(g) == {*GRANT, "id", "task", "one_start"} and _is_grant(g) and isinstance(g["id"], str) and re.fullmatch("[0-9a-f]{32}", g["id"]) and isinstance(g["one_start"], bool)
                         and (g["task"] is None or isinstance(g["task"], str)))


def stored(root) -> tuple[dict, str]:
    """(everything recorded for this project, expired or not; digest of exactly the bytes it was read from)."""
    p = path_for(root)
    try:
        raw = p.read_bytes()
        rec = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        raise SystemExit("Not authorized: no permission is recorded for an agent in this project. " + HOW + "taskrail authorize --help") from None
    except (OSError, ValueError, RecursionError):
        raise SystemExit("Not authorized: the permission file cannot be read. " + HOW + "taskrail authorize --help") from None
    ok = (isinstance(rec, dict) and FIELDS <= set(rec) <= FIELDS | OPTIONAL and rec["version"] == VERSION and _is_grant(rec)
          and isinstance(rec.get("answers", {}), dict) and all(map(_is_answer, rec.get("answers", {}).values())) and _strings(rec.get("refused", []))
          and (rec.get("known_worker") is None or (_strings(rec["known_worker"]) and bool(rec["known_worker"]))) and isinstance(rec.get("ask_each", False), bool)
          and isinstance(rec.get("known_files", {}), dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in rec.get("known_files", {}).items()))
    if not ok:
        raise SystemExit("Not authorized: the permission file is damaged. " + HOW + "taskrail authorize --help")
    if rec.get("project") != _project(root):
        raise SystemExit("Not authorized: the permission belongs to another project folder. " + HOW + "taskrail authorize --help")
    for a in rec.get("answers", {}).values():
        if a.get("by") == "in the client's own prompt":  # 0.2.1 took a yes over the MCP connection, where the program at the other end could give it to itself
            a["grant"] = None
    return rec, hashlib.sha256(raw).hexdigest()


def _used(root, grant_id: str) -> Path:
    return path_for(root).with_name(f"{path_for(root).stem}.{grant_id}.used")


def sources(root, task_id=None, started=False) -> tuple[list[dict], str]:
    """(every permission that is valid now for this task, digest): the one for all tasks, then those a person gave in answer to a request. They
    are not merged: each holds only with its own limits, files and end. started: this run has already taken its one start."""
    rec, digest = stored(root)
    now, more = time.time(), {k: rec.get(k) for k in ("refused",)}
    out = [{**{k: rec[k] for k in GRANT}, **more, "source": "standing"}] if now < rec["expires"] else []
    for a in rec.get("answers", {}).values():
        g = a["grant"]
        if g and now < g["expires"] and g["task"] in (None, task_id):
            used = g["one_start"] and not started and _used(root, g["id"]).exists()
            out.append({**g, **more, "source": g["id"], "used": used, **({"worker": None, "commands": []} if used else {})})
    if not out:
        _read(root)  # raises, with the reason
    return out, digest


_CHOSEN: dict = {}  # task id: the permission worker_command() used, for begin() in the same process
_AGENT: dict = {}  # task id: the approved OpenClaw agent call it started, for close_agent()


def begin(root, task: dict, command: str | None, copy=None, hold: Hold | None = None) -> str | None:
    """Last step before an agent's worker starts (command None: the worker agent). Returns the one permission this start rests on. If it is for
    one start, it is used up here, once, also when two runs ask at the same moment. hold: keeps the approved files as they are until it is released."""
    if not from_agent():
        return None
    found, digest = sources(root, task.get("id"))
    if command is None:
        s = next((s for s in found if s["worker"] and s["source"] == _CHOSEN.pop(task.get("id"), None)), None)
        if not s:
            raise SystemExit(USED if any(x.get("used") for x in found) else GONE)
    else:
        s = _allowed(root, task["execution"]["budget"], command, task.get("id"), copy=copy)
    if hold:
        hold.take(root, copy, s["files"].get(WORKER if command is None else command, {}))
    _still(root, digest, task.get("id"), s["source"])
    if s.get("one_start"):
        try:
            os.close(os.open(_used(root, s["source"]), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        except FileExistsError:
            raise SystemExit(USED) from None
    return s["source"]


GONE = "Not authorized: the permission changed before the worker could start. Run the task again."
USED = "Not authorized: the user wants to be asked before every start of a worker, and their last yes has been used. Nothing was started. Ask again with taskrail_permission."


class Refused(SystemExit):
    """The person said no to exactly this."""


def refused(rec: dict, entry: str, what: str) -> None:
    if entry in (rec.get("refused") or []):
        raise Refused(f"Not authorized: the user said no to {what}. It stays refused until they allow it themselves. Do not ask again and do not work around it; "
                         "go on with what is allowed, and say in your report what was left out.")


def from_agent() -> bool:
    return boundary.context() == "mcp"


def _unchanged(rec: dict, name: str) -> None:
    """Every file recorded for this command when it was approved must still be there, with the same contents."""
    for f, digest in rec["files"].get(name, {}).items():
        try:
            same = _digest(f) == digest
        except OSError:
            same = False
        if not same:
            raise SystemExit(f"Not authorized: {f} changed since the user approved it (an update does that too). " + HOW
                             + "name the worker, command or check again with taskrail authorize, or run setup-openclaw again")


class Hold:
    """The approved files stay the ones that were compared, from the comparison until release() or the end of this object.
    Windows: each file is kept open so that nobody can write, replace, rename or delete it, or rename a folder above it. That holds the real
    file, not a link on the way to it, so a file reached through a link inside the project is refused.
    POSIX has no such lock. There a script is refused if another user could change it, or any folder or link on the way to it."""

    def __init__(self) -> None:
        self.open: list = []

    def take(self, root, copy, files: dict) -> None:
        for f, digest in files.items():
            for p in filter(None, (f, _in_copy(root, copy, f))):  # an absolute path starts the original, a relative one the copy
                try:
                    if os.name == "nt":
                        self.open.append(_open_locked(p))
                        if _through_link(self.open[-1], p, (root, copy)):
                            raise SystemExit(f"Not authorized: {p} is reached through a link (junction) inside the project, which can be turned to another file while it runs. "
                                             "Nothing was started. The user can allow the command with the real path instead.")
                        same = hashlib.sha256(self.open[-1].read()).hexdigest() == digest
                    else:
                        data = Path(p).read_bytes()
                        where = None if data[:4] in BINARY else _others_can_change(p)
                        if where:
                            raise SystemExit(f"Not authorized: other users can change {where}, so {p} may not stay what the user approved. Nothing was started. "
                                             "The user can take that right away (chmod go-w, or chown), or keep the script in a folder of their own.")
                        same = _digest(p) == digest  # read after the look at the rights
                except OSError as exc:
                    raise SystemExit(f"Not authorized: {p} cannot be kept unchanged while it runs ({exc.strerror or type(exc).__name__}). Nothing was started; "
                                     "close the program that is writing to it, then run the task again.") from None
                if not same:
                    raise SystemExit(f"Not authorized: {p} changed since the user approved it. Nothing was started. " + HOW + "allow it again with taskrail authorize")

    def release(self) -> None:
        while self.open:
            self.open.pop().close()

    __del__ = release


# ELF and Mach-O. A compiled program is not refused for its place: the libraries beside it were never recorded either
BINARY = {b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}


def _open_locked(path):
    """Windows: open for reading while others may only read. Fails if somebody has it open for writing."""
    import ctypes, msvcrt
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    h = k.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x80, None)  # GENERIC_READ, FILE_SHARE_READ only, OPEN_EXISTING
    if h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY), "rb")


def _through_link(held, path, folders) -> bool:
    """Windows: is the open file elsewhere than its path below one of these folders says? Asked of the open file, so nobody can change the answer."""
    import msvcrt
    from .safedir import _final_nt
    real = _final_nt(msvcrt.get_osfhandle(held.fileno()))
    real = "\\\\" + real[8:] if real.startswith("\\\\?\\UNC\\") else real.removeprefix("\\\\?\\")
    path = os.path.abspath(path)
    for base in {b for d in folders if d for b in (os.path.abspath(d), os.path.realpath(d))}:
        if os.path.normcase(path).startswith(os.path.normcase(base).rstrip(os.sep) + os.sep):
            if os.path.normcase(os.path.join(os.path.realpath(base), os.path.relpath(path, base))) != os.path.normcase(real):
                return True
    return False


def _others_can_change(path) -> str | None:
    """POSIX: the first file, folder or link on the way to `path` that a user other than this one and root could change or replace."""
    import grp, pwd
    me, trusted = os.geteuid(), {0, *([80] if sys.platform == "darwin" else [])}  # macOS: the group admin can become root anyway
    try:  # the private group many systems give each user
        user, group = pwd.getpwuid(me), grp.getgrgid(pwd.getpwuid(me).pw_gid)
        if group.gr_name == user.pw_name and not set(group.gr_mem) - {user.pw_name}:
            trusted.add(group.gr_gid)
    except KeyError:
        pass
    todo, seen = [os.path.abspath(path)], set()
    while todo:
        p = todo.pop()
        if p in seen:
            continue
        seen.add(p)
        st = os.lstat(p)
        if st.st_uid not in (0, me):
            return p
        if stat.S_ISLNK(st.st_mode):
            todo.append(os.path.join(os.path.dirname(p), os.readlink(p)))  # not normalised: ".." counts from where a link leads
        elif not (stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX) and (st.st_mode & 0o002 or st.st_mode & 0o020 and st.st_gid not in trusted):
            return p  # in a sticky folder such as /tmp nobody can replace what belongs to somebody else
        if os.path.dirname(p) != p:
            todo.append(os.path.dirname(p))
    return None


def require_same_files(root, copy, command: str, task_id=None) -> None:
    """For a worker in a private copy of the project: the approved script it will start there is the approved one."""
    _first([s for s in sources(root, task_id)[0] if command in s["commands"]], lambda s: _same_files(root, copy, s["files"].get(command, {})))


def _same_files(root, copy, files: dict) -> None:
    for f, digest in files.items():
        p = _in_copy(root, copy, f)
        if p and _digest(p) != digest:
            raise SystemExit(f"Not authorized: {f} changed since the project was copied. Nothing was started; run the task again.")


def _in_copy(root, copy, f: str) -> Path | None:
    """Where the private copy of the project has this file; None if there is no copy or the file is not in the project."""
    if copy and os.path.realpath(copy) != os.path.realpath(root):
        for base in {os.path.abspath(root), os.path.realpath(root)}:
            if os.path.normcase(f).startswith(os.path.normcase(base).rstrip(os.sep) + os.sep):  # by the name it is started with, as the worker will
                return Path(copy) / os.path.relpath(f, base)
    return None


def _budget(rec: dict, task: dict) -> None:
    b = (task.get("execution") or {}).get("budget") or {}
    for key, name in (("max_tokens", "tokens"), ("max_minutes", "minutes")):
        v = b.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 < v <= rec[key]:
            raise SystemExit(f"Not authorized: the task's limit of {v} {name} is above the permitted {rec[key]:g}. Create the task with a smaller limit, or ask the user.")
    if rec.get("max_usd") is not None and not (_num(b.get("max_usd")) and b["max_usd"] <= rec["max_usd"]):
        raise SystemExit(f"Not authorized: the user allowed tasks with a dollar limit of at most ${rec['max_usd']:g}. Create the task with max_usd, or ask the user.")


def require_command(root, task: dict, command: str) -> None:
    """A worker command requested through MCP must be one the user listed, character for character."""
    if from_agent():
        _allowed(root, (task.get("execution") or {}).get("budget") or {}, command, task.get("id"))


def _allowed(root, budget: dict, command: str, task_id=None, source=None, copy=None) -> dict:
    """The one permission that covers command, limits and files (also those in a private copy). source: only this one, whose start is already taken."""
    found, digest = sources(root, task_id, started=source is not None)
    refused(found[0], command, "this worker command")
    fits = [s for s in found if command in s["commands"] and source in (None, s["source"])]
    if not fits:
        if source and any(command in s["commands"] for s in found):
            raise SystemExit(GONE)
        if any(s.get("used") for s in found):
            raise SystemExit(USED)
        raise SystemExit("Not authorized: this worker command is not one the user approved; nothing was started. "
                         + ("Use the approved worker: call taskrail_run with `instructions` and no `command`. " if any(s["worker"] for s in found) else "")
                         + HOW + "taskrail authorize --command \"...\"")

    def fit(s):
        _unchanged(s, command)
        _budget(s, {"execution": {"budget": budget}})
        _same_files(root, copy, s["files"].get(command, {}))
    s = _first(fits, fit)
    _still(root, digest, task_id, s["source"])
    return s


def _first(found: list[dict], check) -> dict:
    """The first permission that passes; else the reason why the last one does not."""
    why = SystemExit(GONE)
    for s in found:
        try:
            check(s)
            return s
        except SystemExit as exc:
            why = exc
    raise why


def _still(root, digest: str, task_id, source: str) -> dict:
    """This one permission, if the record it is still exactly this one and not expired. Asked again after comparing file contents, which can take a while."""
    found, now = sources(root, task_id, started=True)
    if now != digest:
        raise SystemExit(GONE)
    for s in found:
        if s["source"] == source:
            return s
    raise SystemExit("Not authorized: the permission has expired. " + HOW + "taskrail authorize --help")


def require_check(root, command, task_id=None) -> Hold | None:
    """The same for checks: an unlisted check would be a way to run any command. The caller keeps the result until the check has ended."""
    if not from_agent():
        return None
    found, digest = sources(root, task_id)
    refused(found[0], command, f"this check, so it was not run: {command}")
    fits = [s for s in found if command in s["checks"]]
    if not fits:
        raise SystemExit(f"Not authorized: this check is not one the user approved; it was not run: {command}\n" + HOW + "taskrail authorize --check \"...\" (exactly this text)")
    s = _first(fits, lambda s: _unchanged(s, command))
    hold = Hold()
    hold.take(root, None, s["files"].get(command, {}))
    _still(root, digest, task_id, s["source"])
    return hold


def last_words(rec: dict, task_id) -> dict[str, bool]:
    """What the person last said about each item that TaskRail cannot enforce. A yes counts for its own task; a no for every task, until a yes."""
    out: dict[str, bool] = {}
    for _, k, yes, task in sorted((at, k, yes, a["task"]) for a in rec.get("answers", {}).values() for k, (yes, at) in a["told"].items()):
        if yes and task != task_id:
            if out.get(k) is False:
                del out[k]
        else:
            out[k] = yes
    return out


def told(root, task_id) -> str:
    """What the person said no to, as a sentence for the worker agent. TaskRail cannot stop a running worker from doing it."""
    rec = stored(root)[0]
    text = "; ".join([f"run {c}" for c in rec.get("refused", []) if c != WORKER] + [k for k, yes in last_words(rec, task_id).items() if not yes])
    return " The user said no to the following, so do not do it, also not in another way: " + re.sub(r'["%&|<>^!\s]+', " ", text) + "." if text else ""


def is_batch(root) -> bool:
    """Does the worker agent start through a Windows batch file?"""
    rec = stored(root)[0]
    return str((rec.get("worker") or rec.get("known_worker") or [""])[0]).lower().endswith((".cmd", ".bat"))


def worker_argv(root, instructions: str, rec: dict | None = None) -> list[str]:
    rec = rec or load(root)
    if not rec["worker"]:
        refused(rec, WORKER, "the worker agent")
        raise SystemExit(USED if rec.get("used") else "Not authorized: no worker agent is approved for this project, so `instructions` cannot be used. "
                         + ("The user approved these worker commands; start one with `command` (exactly this text) and without `instructions`: " + "; ".join(rec["commands"])
                            if rec["commands"] else HOW + "taskrail authorize --worker \"...\" (an OpenClaw agent) or --command \"...\" (any other worker)"))
    argv = rec["worker"]
    _unchanged(rec, WORKER)
    if not instructions.strip() or instructions.startswith("-") or "\0" in instructions or len(instructions) > 30_000:
        raise SystemExit("The worker's instructions must be plain text of 1 to 30000 characters that does not start with '-'.")
    # The agent runs in OpenClaw's gateway, which goes on when TaskRail stops the client: give the gateway the run's time limit too.
    limit = os.environ.get("TASKRAIL_RUN_SECONDS", "")
    given = next((argv[i + 1] if w == "--timeout" else w[10:] for i, w in enumerate(argv) if w.startswith("--timeout=") or w == "--timeout" and i + 1 < len(argv)), "")
    if limit.isdigit() and not (given.isdigit() and 0 < int(given) < int(limit)):  # the last --timeout counts; a shorter one the user chose stays
        argv = [*argv, "--timeout", limit]
    argv = [*argv, "--session-id", os.environ.get("TASKRAIL_AGENT_SESSION") or f"taskrail-{uuid.uuid4().hex[:10]}", "-m", instructions]
    try:
        boundary.check_batch_arguments(argv, strict=len(argv) - 1)  # written by an agent: refused also where quotes would protect it
    except boundary.BatchArgument as exc:
        raise SystemExit(f"{exc} The user can do that with `taskrail authorize --worker` or `setup-openclaw --openclaw`. Until then write the instructions "
                         "on one line without \" % & | < > ^ !.") from None
    return argv


def worker_command(root, task: dict, instructions_file: Path) -> str:
    """The fixed command line `run --instructions` starts. The instructions never pass through a shell."""
    found, digest = sources(root, task.get("id"))  # one reading for the check, the budget and the launch
    text = instructions_file.read_text(encoding="utf-8") + told(root, task.get("id"))

    from . import isolation
    boxed = isolation.load(root)["agent"] if isolation.required(root, task) and isolation.load(root) else ""
    if boxed:
        text += isolation.brief(task)
        instructions_file.write_text(text, encoding="utf-8")

    def fit(s):
        worker_argv(root, text, s)  # refuse before anything starts
        if from_agent():
            _budget(s, task)
    use = _first([s for s in found if s["worker"]] or sorted(found, key=lambda s: bool(s.get("used"))), fit)
    _CHOSEN[task.get("id")] = use["source"]
    _AGENT[task.get("id")] = isolation.on_agent(use["worker"], boxed) if boxed else list(use["worker"])
    argv = python_argv("authorization.main", str(instructions_file), digest, task.get("id") or "", use["source"], *([boxed, _short(_launcher(use["worker"]))] if boxed else []))
    return " ".join(f'"{a}"' for a in (x.replace("\\", "/") for x in argv)) if os.name == "nt" else shlex.join(argv)


def _launcher(argv: list) -> list | None:
    """The part before OpenClaw's `agent` command: program, script and global options (--profile NAME, --dev, --no-color)."""
    cut = next((i for i, w in enumerate(argv) if i and w == "agent" and argv[i - 1] not in ("--profile", "--log-level", "--container")), None)
    return argv[:cut] if cut else None


def agent_session(task_id, session: str) -> dict | None:
    """The OpenClaw session the approved worker is about to get, as written into the task before the start. None: there is no gateway to ask."""
    argv = _AGENT.get(task_id)
    if not argv or "--local" in argv:  # --local: the program ends its work itself
        return None
    names = [argv[i + 1] if w == "--agent" else w[8:] for i, w in enumerate(argv) if w.startswith("--agent=") or w == "--agent" and i + 1 < len(argv)]
    name = (names or ["main"])[-1]
    return {"id": session, "agent": name, "key": f"agent:{name.lower()}:explicit:{session}", "launcher": _short(_launcher(argv)), **({} if names else {"guessed": True})}


def _short(launcher) -> str:
    return hashlib.sha256(json.dumps(launcher).encode()).hexdigest()[:16]


def saw_session(entry: dict, stdout: str) -> None:
    """The worker's own report names the key. Then "no such session" can only be a mistake, never an answer."""
    found = re.search(r'"(agent:([^":\s]{1,100}):[^"\s]{0,100}?:?' + re.escape(entry["id"]) + ')"', stdout or "")
    if found:
        entry.update(seen=True, key=found.group(1), agent=found.group(2))
        entry.pop("guessed", None)


def approved_launcher(rec: dict, short: str | None = None) -> list | None:
    """The OpenClaw program with its profile that a person approved or set up (`short`: the one that started this worker), to end or look at what
    it started. It is a start like any other: for an agent only while the program and its scripts are as they were recorded. A permission that
    ended or was refused later does not matter: closing takes work away, it does not add any."""
    changed = None
    grants = [(g["worker"], g["files"].get(WORKER)) for g in (rec, *(a["grant"] for a in rec.get("answers", {}).values() if a["grant"])) if g["worker"]]
    for argv, files in [*grants, *([(rec["known_worker"], rec.get("known_files"))] if rec.get("known_worker") else [])]:
        found = _launcher(argv)
        if not found or short not in (None, _short(found)):
            continue
        if not from_agent():  # a person's own command
            return found
        try:
            if not files or os.path.abspath(found[0]) not in files:
                raise SystemExit("Not authorized: the contents of the approved OpenClaw program were not recorded. " + HOW + "run setup-openclaw again")
            _unchanged({"files": {WORKER: files}}, WORKER)
            return found
        except SystemExit as exc:
            changed = changed or exc
    if changed:
        raise changed
    return None


def close_agent(root, task_id, entry: dict, env: dict) -> str | None:
    """End the OpenClaw session of a run that is over. A command the agent left running lives in OpenClaw's gateway, not under TaskRail, and wakes the
    agent when it ends: files would change after the check, and tokens would be used that nobody counts. Archiving stops both and keeps the transcript.
    The program comes from the user's permission, never from the task file. None when it is closed, else why not."""
    from .shell import run_tree
    if not re.fullmatch(r"taskrail-[0-9a-f]{10}", str(entry.get("id"))) or not re.fullmatch(r"agent:[^\s\"%&|<>^!]{1,200}:" + entry["id"], str(entry.get("key"))) \
            or not re.fullmatch(r"\w[\w.-]{0,99}", str(entry.get("agent"))):
        return "its record in the task is damaged"
    try:
        rec = stored(root)[0]
    except SystemExit as exc:
        return str(exc)
    try:
        launcher = approved_launcher(rec, str(entry.get("launcher")))
    except SystemExit as exc:
        return str(exc)
    if launcher is None:
        return "the OpenClaw program that ran it is no longer the approved one"
    try:
        done = run_tree([*launcher, "sessions", "archive", entry["key"], "--agent", entry["agent"], "--json"], shell=False, env=env, timeout=60)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return type(exc).__name__
    try:
        out = done.stdout or ""
        doc = json.loads(out[out.index("{"):])
        row = next((r for r in doc.get("results") or [] if r.get("key") == entry["key"]), {})
        if row.get("ok") is True or row.get("status") == "not_found" and not entry.get("seen") and not entry.get("guessed"):
            return None
        why = row.get("error") or (doc.get("error") or {}).get("message") or out
    except (ValueError, TypeError, AttributeError, RecursionError):
        why = done.stderr or done.stdout or f"exit code {done.returncode}"
    return " ".join(str(why).split())[:200]


def launch_argv(task: dict, command: str, agent: bool = True, project=None, source=None) -> list[str]:
    """What a hardware queue starts in place of the command: after the wait, launch() checks that this run is still there and, for a command
    an agent asked for, the permission again; then it starts it."""
    from .proctree import started
    b = task["execution"]["budget"]
    return python_argv("authorization.launch", json.dumps({"command": command, "agent": agent, "project": str(project) if project else None, "task": task.get("id"), "source": source, "runner": os.getpid(), "started": started(os.getpid()), "budget": {k: b.get(k) for k in ("max_tokens", "max_minutes", "max_usd")}}, ensure_ascii=False))


def refusal_file(usage_file) -> Path:
    return Path(usage_file).with_name("refused.txt")


def _refuse(reason) -> None:
    """Refused at the last moment: tell the waiting TaskRail, so that the run is not recorded as a failure of the worker."""
    if os.environ.get("TASKRAIL_USAGE_FILE"):
        refusal_file(os.environ["TASKRAIL_USAGE_FILE"]).write_text(str(reason), encoding="utf-8")
    raise SystemExit(str(reason))


def launch() -> int:
    """Started by the hardware queue when it is this run's turn."""
    p = json.loads(sys.argv[1])
    from .shell import shell_argv
    hold = Hold()  # until the worker has ended (Windows)
    try:
        argv, shell, _ = shell_argv(p["command"])
        if p["agent"]:
            project = p.get("project") or Path.cwd()  # the worker may start in a private copy of it
            s = _allowed(project, p["budget"], p["command"], p.get("task"), source=p.get("source"), copy=Path.cwd())
            hold.take(project, Path.cwd(), s["files"].get(p["command"], {}))
        from .cli import pid_alive
        from .proctree import started
        if not pid_alive(p["runner"]) or started(p["runner"]) != p["started"]:  # gone, or its number now belongs to another process
            raise SystemExit("Not started: the TaskRail run that waited for this turn has ended.")  # last step before the start
    except SystemExit as exc:
        _refuse(exc)
    if os.name != "nt":
        argv = ["/bin/sh", "-c", p["command"]] if shell else argv
        for s in ("SIGPIPE", "SIGXFSZ"):  # Python ignores these; a program started normally does not
            if hasattr(signal, s):
                signal.signal(getattr(signal, s), signal.SIG_DFL)
        os.execvp(argv[0], argv)
    try:
        return subprocess.call(argv, shell=shell)
    finally:
        hold.release()


def _mark(rec: dict, entry: str) -> str:
    try:
        _unchanged(rec, entry)
        return ""
    except SystemExit:
        return "   [CHANGED since you allowed it: TaskRail refuses it until you allow it again]"


def describe(rec: dict) -> list[str]:
    out = []
    if rec["worker"]:
        out.append("worker:   " + shlex.join(rec["worker"]) + " -m <instructions>" + _mark(rec, WORKER))
    out += ["command:  " + c + _mark(rec, c) for c in rec["commands"]] + ["check:    " + c + _mark(rec, c) for c in rec["checks"]]
    out.append(f"project:  {rec['project']}")
    out.append(f"limits:   {rec['max_tokens']} tokens and {rec['max_minutes']:g} minutes per task; until {day(rec['expires'])}")
    out.append(f"dollars:  only tasks with a dollar limit of at most ${rec['max_usd']:g}" if rec.get("max_usd") else "dollars:  no limit in this permission; a task can have its own (taskrail budget --task ID shows it)")
    return out


def day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


def show(root) -> list[str]:
    rec, out, now = stored(root)[0], [], time.time()
    if now < rec["expires"]:
        out += ["Allowed for every task in this project:", *("  " + x for x in describe(rec))]
    for rid, a in rec.get("answers", {}).items():
        g = a["grant"]
        if g and now < g["expires"]:
            used = g["one_start"] and _used(root, g["id"]).exists()
            out += [f"Allowed by your answer to request {rid}, for " + (f"task {g['task']} only:" if g["task"] else "every task in this project:"),
                    *("  " + x + (" (one start" + (", used)" if used else ")") if g["one_start"] and x.startswith(("worker:", "command:")) else "")
                      for x in describe({**g, "project": rec["project"]}))]
        words = [k for k, yes in last_words(rec, a["task"]).items() if yes] if g and now < g["expires"] else []
        if words:
            out.append("  also allowed, but not enforced: " + "; ".join(words))
    said_no = [k for k, yes in last_words(rec, None).items() if not yes]
    if not out:
        if not rec.get("refused") and not said_no:
            _read(root)  # raises, with the reason
        out.append("Nothing is allowed in this project now.")  # what was refused still counts
    out += ["Refused in every task:  " + ("the worker agent" if c == WORKER else c) for c in rec.get("refused", [])]
    out += ["Refused in every task, but not enforced (the worker is told):  " + k for k in said_no]
    if rec.get("ask_each"):
        out.append("You are asked before every start of a worker.")
    from . import isolation
    box = isolation.load(root)
    if box:
        out.append("Isolation: the last setup did not finish; tasks that need it are refused." if box.get("unfinished") else f"Isolation: {'every task needs' if box['always'] else 'tasks made with --isolation openshell need'} OpenClaw's agent '{box['agent']}' in OpenShell, policy {box['policy_hash'][:12]} ({box['policy']}).")
    out += ["Not controlled by TaskRail:",
            "  - what a started worker or check does: it can read, change and delete whatever your user account can, use the network, publish and start programs",
            "  - what your agent does with its own tools, without TaskRail",
            "  - commands you type yourself; other programs of your user account can also edit this permission",
            "Accepting results, merging and publishing need your separate approval in TaskRail."]
    out.append("Withdraw everything: taskrail authorize --revoke" + ("   One answer: taskrail authorize --revoke --request ID" if rec.get("answers") else ""))
    return out


class Changed(SystemExit):
    """The record is not the one the person saw."""


@contextlib.contextmanager
def writing(root, before="any"):
    """Every change of the record happens in here. before: the digest the person's answer was based on."""
    from .ledgerio import file_lock
    with file_lock(path_for(root)) as held:
        if not held:
            raise SystemExit("The permission file is in use. Nothing was changed; try again.")
        if before != "any" and previous(root)[2] != before:
            raise Changed("The permission changed while you were answering, so your answer was not used. Look at it again: run the same command.")
        yield


def previous(root) -> tuple[dict, dict, str | None]:
    """(the valid permission for all tasks, or an empty one; the OPTIONAL fields; digest), for a person who changes it."""
    none = {"worker": None, "commands": [], "checks": [], "files": {}, "max_tokens": DEFAULT_MAX_TOKENS, "max_minutes": DEFAULT_MAX_MINUTES, "expires": time.time() + DEFAULT_DAYS * 86400}
    try:
        rec, digest = stored(root)
    except SystemExit:
        return none, {}, None
    return rec if time.time() < rec["expires"] else none, {k: rec[k] for k in OPTIONAL if k in rec}, digest


def ask(question: str) -> str:
    try:
        return input(question).strip().lower()
    except EOFError:  # Windows calls the null device a terminal
        return ""


def add_arguments(p) -> None:
    p.add_argument("--worker", metavar="CMD", help='OpenClaw agent call without the message, e.g. "openclaw agent --agent main --json".')
    p.add_argument("--command", action="append", default=[], help="An exact worker command line an agent may start. Can be repeated.")
    p.add_argument("--check", action="append", default=[], help="An exact check command an agent may run. Can be repeated.")
    p.add_argument("--days", type=float, help=f"How long the permission lasts (default {DEFAULT_DAYS}).")
    p.add_argument("--max-tokens", type=int, help=f"Largest token limit per task (default {DEFAULT_MAX_TOKENS}).")
    p.add_argument("--max-minutes", type=float, help=f"Largest time limit per run (default {DEFAULT_MAX_MINUTES}).")
    p.add_argument("--request", metavar="ID", help="Answer the numbered request of an agent: all, none, 1,3 or all except 4. Needs a terminal. With --revoke: withdraw that answer.")
    p.add_argument("--show", action="store_true", help="Show the current permission and stop.")
    p.add_argument("--revoke", action="store_true", help="Withdraw the permission.")
    p.add_argument("--session-closed", metavar="TASK", help="You ended the OpenClaw session of this task's last worker yourself, or OpenClaw is gone: allow checks again.")
    p.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")


def command(args) -> int:
    root = Path.cwd()
    if args.show:
        print("\n".join(show(root)))
        return 0
    boundary.require_authority("taskrail authorize")
    if args.session_closed:
        from .cli import forget_sessions
        return forget_sessions(root, args.session_closed)
    if args.request:
        from . import consent
        if args.worker or args.command or args.check or args.yes or args.days or args.max_tokens or args.max_minutes:
            raise SystemExit("--request goes alone: TaskRail shows the request and you answer it in this terminal.")
        return consent.withdraw(root, args.request) if args.revoke else consent.answer_in_terminal(root, args.request)
    if args.revoke:
        with writing(root):
            path_for(root).unlink(missing_ok=True)
            for f in _dir().glob(f"{path_for(root).stem}.*.used"):
                f.unlink(missing_ok=True)
        print("Withdrawn: an agent can start nothing through TaskRail in this project. A worker that already runs is not stopped, and its changes stay.")
        return 0
    old, more, before = previous(root)
    from .setup_openclaw import split_command
    worker = split_command(args.worker) if args.worker else old["worker"]
    if args.worker and worker and re.split(r"[\\/]", worker[0])[-1].lower().rsplit(".", 1)[0] in ("claude", "codex", "taskrail-usage-wrap"):
        raise SystemExit("--worker takes an OpenClaw agent call only: TaskRail adds OpenClaw's own options (--session-id, -m) to it. Allow this program with "
                         "--command instead, as a fixed command line that reads its task from a file. Example in docs/MCP.md, \"Claude Code for one project\".")
    if args.days and not 0 < args.days <= 3650:
        raise SystemExit("days must be greater than zero, at most 3650.")
    if not (args.worker or args.command or args.check or args.days or args.max_tokens or args.max_minutes):
        raise SystemExit("Say what to allow: --worker, --command or --check. See taskrail authorize --help")
    new = dict(worker=worker, commands=list(dict.fromkeys(old["commands"] + args.command)), checks=list(dict.fromkeys(old["checks"] + args.check)),
               expires=time.time() + args.days * 86400 if args.days else old["expires"], max_tokens=args.max_tokens or old["max_tokens"], max_minutes=args.max_minutes or old["max_minutes"])
    print(f"An agent may then start this through TaskRail in {root}, without asking again:")
    for k in ("worker", "commands", "checks"):
        for c in ([shlex.join(new[k])] if k == "worker" and new[k] else new[k] or []):
            print(f"  {k.rstrip('s')}: {c}")
    print(f"  up to {new['max_tokens']} tokens and {new['max_minutes']:g} minutes per task, until {day(new['expires'])}")
    print("  Not included: accepting results, merging, publishing. A worker keeps all rights of its own program (files, network). Withdraw: taskrail authorize --revoke")
    if more.get("ask_each") and (args.worker or args.command):
        print("  This ends your setting to be asked before every start of a worker.")
        more.pop("ask_each")
    if not args.yes:
        if not (sys.stdin and sys.stdin.isatty()):
            print("No terminal to ask in, so nothing was changed. Add --yes to approve this.")
            return 2
        if ask("Allow? [y/N] ") not in ("y", "yes"):
            print("Nothing was changed.")
            return 1
    named = {*args.command, *args.check, *([WORKER] if args.worker else [])}
    more["refused"] = [c for c in more.get("refused", []) if c not in named]
    with writing(root, before):
        grant(root, **new, keep={k: v for k, v in old["files"].items() if k not in named}, more=more)
    print("Recorded.")
    return 0


def main() -> int:
    """Started by TaskRail as the worker process: build the approved call again from the permission file and run it with token counting."""
    from . import usage_wrap
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    hold = Hold()
    try:
        rec = _still(Path.cwd(), *sys.argv[2:5])
        argv = worker_argv(Path.cwd(), text + told(Path.cwd(), sys.argv[3]), rec)
        if len(sys.argv) > 5:  # the task needs isolation: the same program, but the agent that works in the sandbox
            from .isolation import on_agent
            if _short(_launcher(argv)) != sys.argv[6]:
                raise SystemExit("The approved worker changed after its sandbox was looked at. Nothing was started.")
            argv = on_agent(argv, sys.argv[5])
        hold.take(Path.cwd(), None, rec["files"].get(WORKER, {}))
        _still(Path.cwd(), *sys.argv[2:5])  # the run may have waited for its turn
    except SystemExit as exc:
        _refuse(exc)
    try:
        return usage_wrap.main(["--format", "openclaw", "--", *argv])
    finally:
        hold.release()

