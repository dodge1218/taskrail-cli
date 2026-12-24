"""Tasks whose worker may run only inside an OpenShell sandbox: `taskrail isolate` (setup, by a person) and `taskrail new --isolation openshell`.

Who does what: OpenClaw makes the sandbox, one for each worker start, through its own OpenShell plugin. OpenShell enforces the policy. TaskRail
decides whether the worker may start at all, copies the inputs in, brings back only the declared files, keeps the evidence, deletes the sandbox
and judges. Nothing here enforces a file or network rule itself, and a passed isolation check does not say that a run was secure.

The setup is kept next to the user's permission, outside the project. A task that needs isolation never runs any other way: whatever cannot be
confirmed before the start means that nothing starts, and whatever cannot be confirmed afterwards means that the task is not verified."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath
from typing import Any

from . import authorization, boundary
from .projectcopy import _straight

NAME = "worker_in_openshell"
REMOTE = "/sandbox"  # the plugin's own default for the agent's folder in the sandbox
# Tools of OpenClaw that act inside the sandbox. All others (web_fetch, browser, github_publish, starting other agents, tool servers) run in
# OpenClaw's gateway on the host, where OpenShell sees nothing: an agent that has one of them is not isolated.
INSIDE = ("exec", "process", "read", "ls", "write", "edit", "apply_patch")
MAX_BYTES = 64 << 20  # taken back from one run
SECRET = re.compile(r"(^|/)(\.env(\.[^/]*)?|\.netrc|\.npmrc|\.pypirc|id_[a-z0-9]+|[^/]*\.(pem|key|p12|pfx|kdbx))$", re.I)
HARMLESS = {"view_image", "session_status", "get_goal", "create_goal", "update_goal"}
LOG_LINES = 50000
_QUIET = 0x08000000 if os.name == "nt" else 0  # no window


class Problem(Exception):
    """Why isolation cannot be confirmed."""


# ---------------------------------------------------------------- the setup a person made
def folder(root) -> Path:
    p = authorization.path_for(root)
    return p.parent.parent / "isolation" / p.stem


def load(root) -> dict | None:
    p = folder(root) / "setup.json"
    try:
        rec = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise SystemExit(f"The isolation setup cannot be read: {p}. In your terminal: taskrail isolate --help") from None
    texts = ("project", "agent", "policy", "policy_sha", "image", "inbox", *(() if isinstance(rec, dict) and rec.get("unfinished") else ("policy_hash",)))
    if not (isinstance(rec, dict) and all(isinstance(rec.get(k), str) and rec[k] for k in texts) and isinstance(rec.get("always"), bool)
            and isinstance(rec.get("openshell"), str) and rec["project"] == authorization._project(root)):
        raise SystemExit(f"The isolation setup is damaged: {p}. In your terminal: taskrail isolate --help")
    return rec


def spec(root) -> dict:
    """The acceptance check that marks a task. It is frozen with the task, with the policy's hash: another policy is another task."""
    rec = load(root)
    if not rec or rec.get("unfinished"):
        raise SystemExit("Isolation is not set up for this project, so a task cannot ask for it. Nothing was created. In your terminal, in the project folder: "
                         "taskrail isolate --agent NAME --policy FILE --image IMAGE")
    return {"name": NAME, "type": "isolation", "backend": "openshell", "policy_hash": rec["policy_hash"], "description": "the worker's commands ran in an OpenShell sandbox with this policy"}


def required(root, task: dict) -> dict | None:
    """The task's isolation check, from the frozen contract or the task file, whichever has one: taking it out of the file changes nothing."""
    from . import verify
    state = Path(root) / ".taskrail"
    contract = verify.latest_contract(state, task["id"]) or {}
    for c in [*(contract.get("acceptance") or []), *(task.get("acceptance_checks") or [])]:
        if isinstance(c, dict) and c.get("type") == "isolation":
            return c
    rec = load(root)
    if rec and rec["always"]:
        raise SystemExit(f"Isolation required: every task of this project needs it now, and {task['id']} was made before that, without it. Nothing was started. Make a new task.")
    return None


def on_agent(argv: list[str], agent: str) -> list[str]:
    """The user's approved OpenClaw call, for the sandboxed agent instead."""
    out, skip = [], False
    for w in argv:
        if skip or w.startswith("--agent=") or w == "--agent":
            skip = w == "--agent"
            continue
        if w.split("=")[0] in ("--local", "--session-key", "--to", "-t", "--channel", "--deliver"):  # these lead to another agent, session or place
            raise SystemExit(f"The approved worker has {w.split('=')[0]}, which does not go together with isolation. Nothing was started.")
        out.append(w)
    cut = len(authorization._launcher(argv) or []) + 1
    if cut == 1:
        raise SystemExit("The approved worker is not an OpenClaw agent call, so it cannot be isolated. Nothing was started.")
    return [*out[:cut], "--agent", agent, *out[cut:]]


def brief(task: dict) -> str:
    files = ", ".join(map(str, task.get("deliverables") or []))
    return (f" You work inside a sandbox. Your folder {REMOTE} holds a copy of the project's files; use it wherever the project folder is named. Only these files are taken back: {files}. "
            "Some paths and network addresses are closed on purpose. If something is refused, do not try to break through. Settings and options that a program offers for such a case are fine to use. "
            "If there is no open way, do not guess: finish what you can and say what is missing and why.")


# ---------------------------------------------------------------- talking to OpenClaw and OpenShell
def _run(argv: list[str], env: dict, timeout: float) -> tuple[int, bytes, str]:
    """Not shell.run_tree: that runs one command at a time, gives text only and has no size limit. At the end of the time everything the program started ends too."""
    late = []

    def end():
        late.append(1)
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_QUIET)
        else:
            with contextlib.suppress(OSError):
                os.killpg(p.pid, signal.SIGKILL)
        p.kill()
    try:
        boundary.check_batch_arguments(argv)
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err, creationflags=_QUIET, start_new_session=os.name != "nt")
            timer = threading.Timer(timeout, end)
            timer.start()
            try:
                raw = p.stdout.read(MAX_BYTES + 1)
                if len(raw) > MAX_BYTES:
                    end()
                code = p.wait()
            finally:
                timer.cancel()
                p.stdout.close()
            err.seek(0)
            text = err.read(100000).decode("utf-8", "replace")
    except (OSError, ValueError, SystemExit) as exc:
        raise Problem(f"{Path(argv[0]).name} did not answer ({type(exc).__name__})") from None
    if len(raw) > MAX_BYTES:
        raise Problem(f"more than {MAX_BYTES >> 20} MiB came back")
    if late:
        raise Problem(f"{Path(argv[0]).name} did not answer within {timeout:.0f} seconds")
    return code, raw, text


def _ask(argv: list[str], env: dict, timeout: float = 60) -> tuple[int, str, str]:
    code, out, err = _run(argv, env, timeout)
    return code, out.decode("utf-8", "replace"), err


def _json(argv: list[str], env: dict, what: str) -> dict:
    for wait in (1, 2, 4, 0):
        code, out, err = _ask(argv, env)
        try:
            doc = json.loads(out[out.index("{"):])
            if code == 0 and isinstance(doc, dict):
                return doc
        except (ValueError, RecursionError):
            pass
        if not wait or "retry when it finishes" not in out + err:
            break
        time.sleep(wait)  # OpenClaw maintains its database now and then and asks to come back; this only reads
    said = re.search(r'"message": "((?:[^"\\]|\\.)*)"[^"]*$', out)
    raise Problem(f"{what}: " + (_safe(" ".join((said.group(1) if said else err or out).split()))[-300:] or f"exit code {code}"))


def _launcher(root, short: str | None = None) -> list[str]:
    """The approved OpenClaw program with its profile. `short` names the one that starts, or started, the worker: no other can speak for it."""
    try:
        found = authorization.approved_launcher(authorization.stored(root)[0], short)
    except SystemExit as exc:
        raise Problem(str(exc)) from None
    if found:
        return found
    if short:
        raise Problem("the OpenClaw program that runs the worker is not an approved one any more")
    raise Problem("no OpenClaw agent is approved as worker; first: taskrail setup-openclaw --project .")


def open_folder(path) -> Path | None:
    """A folder above the policy that another user could write to. OpenClaw refuses such a policy, but only when the worker already runs."""
    if os.name != "nt":
        for d in Path(os.path.realpath(path)).parents:
            st = d.stat()
            if st.st_mode & 0o022 and not st.st_mode & 0o1000:
                return d
    return None


def confirm(rec: dict, launcher: list[str], env: dict) -> None:
    """Before a start: is the agent really set up to work only in OpenShell, with this policy? Reads the settings; the sandbox itself is looked at after the run."""
    if hashlib.sha256(Path(rec["policy"]).read_bytes()).hexdigest() != rec["policy_sha"]:
        raise Problem("the policy file changed since you set isolation up")
    if open_folder(rec["policy"]):
        raise Problem(f"other users can write to {open_folder(rec['policy'])}, so OpenClaw would refuse the policy in it; close it: chmod go-w {open_folder(rec['policy'])}")
    with ThreadPoolExecutor(3) as pool:  # each start of OpenClaw takes seconds
        asked = [pool.submit(_json, *q) for q in (
            ([*launcher, "sandbox", "explain", "--agent", rec["agent"], "--json"], env, "OpenClaw cannot say how the agent is sandboxed"),
            ([*launcher, "config", "get", "plugins.entries.openshell", "--json"], env, "OpenClaw has no OpenShell plugin settings"),
            ([rec["openshell"], "sandbox", "list", "-o", "json"], env, "OpenShell does not answer"))]
    box, plug, _ = (a.result() for a in asked)
    s = box.get("sandbox") or {}
    want = {"mode": "all", "backend": "openshell", "scope": "session", "sessionIsSandboxed": True}
    wrong = [f"{k} is {s.get(k)!r}, not {v!r}" for k, v in want.items() if s.get(k) != v]
    if os.path.realpath(str(s.get("effectiveHostWorkspaceRoot"))) != os.path.realpath(rec["inbox"]):
        wrong.append("its folder is not the one TaskRail fills")
    allow = (s.get("tools") or {}).get("allow")
    extra = sorted(set(map(str, allow)) - {*INSIDE, *HARMLESS}) if isinstance(allow, list) else ["unknown"]
    if extra or not allow:  # an empty list means: everything
        wrong.append("it has tools that run outside the sandbox: " + ", ".join(extra[:6] or ["all"]))
    up = box.get("elevated") or {}
    if up.get("allowedByConfig") or up.get("alwaysAllowedByConfig"):
        wrong.append("it may run elevated commands on the host")
    c = plug.get("config") or {}
    if plug.get("enabled") is not True:
        wrong.append("the OpenShell plugin is off")
    if c.get("mode") != "remote":
        wrong.append("the plugin copies everything back to this machine (mode is not remote)")
    if c.get("autoProviders") is not False or c.get("providers"):
        wrong.append("the plugin may hand credentials to the sandbox (autoProviders, providers)")
    if os.path.realpath(str(c.get("policy"))) != os.path.realpath(rec["policy"]) or c.get("from") != rec["image"] or c.get("command", "openshell") != rec["openshell"]:
        wrong.append("the plugin uses another policy, image or OpenShell program than you set up")
    if wrong:
        raise Problem(f"OpenClaw's agent '{rec['agent']}' is not set up for it: " + "; ".join(wrong))


def prepare(root, task: dict, context: dict, session: dict | None, env: dict) -> dict:
    """Everything that must hold before the worker starts, and its inputs. Problem: nothing may start."""
    check, rec = required(root, task), load(root)
    if not rec or rec.get("unfinished"):
        raise Problem("isolation is not set up any more, or the last setup did not finish")
    if not session or session["agent"] != rec["agent"]:
        raise Problem("the setup changed a moment ago; run it again")
    if rec["policy_hash"] != check.get("policy_hash"):
        raise Problem("this task was made for another policy than the one set up now; make a new task")
    if not task.get("deliverables"):
        raise Problem("the task names no files to deliver, and only named files leave the sandbox")
    launcher = _launcher(root, session["launcher"])
    base = Path(context.get("repo") or root)
    names = declared(task["deliverables"], base)
    confirm(rec, launcher, env)
    inbox, scope = Path(rec["inbox"]), [os.path.normpath(str(p)).replace("\\", "/") for p in (task.get("scope") or {}).get("allowed_paths") or ["."]]
    if not (inbox.parent / "setup.json").is_file():
        raise Problem("the folder for the inputs is not TaskRail's own")
    for old in inbox.iterdir():
        shutil.rmtree(old) if old.is_dir() and not old.is_symlink() else old.unlink()
    given = []
    earlier = [str(f.relative_to(base)) for d in names for f in sorted([base / d, *(base / d).rglob("*")]) if f.is_file() and f.is_relative_to(base)]  # a second worker goes on from there
    for rel in dict.fromkeys(p.replace("\\", "/") for p in [*(str(f["path"]) for f in context.get("included") or []), *earlier]):
        source = base / rel
        if SECRET.search(rel):
            print(f"note: {_safe(rel)} looks like a file with secrets and is not given to the sandbox")
            continue
        if not _plain(rel) or source.is_symlink() or not source.is_file() or not _straight(base, rel) or not any(s == "." or rel == s or rel.startswith(s + "/") for s in scope):
            continue
        (inbox / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, inbox / rel)
        given.append(rel)
    return {**rec, "inputs": given, "launcher": launcher}


@contextlib.contextmanager
def turn(root, task: dict):
    """The sandboxed agent has one folder for its inputs, so isolated workers of one project take turns."""
    if not required(root, task) or not load(root):
        yield
        return
    from .ledgerio import file_lock
    with file_lock(folder(root) / "turn") as held:
        if not held:
            raise SystemExit("Another isolated worker of this project is running. Nothing was started; try again when it has ended.")
        yield


# ---------------------------------------------------------------- after the run
def _sandbox_of(session_key: str, launcher: list[str], env: dict) -> str | None:
    doc = _json([*launcher, "sandbox", "list", "--json"], env, "OpenClaw cannot list its sandboxes")
    names = [c.get("containerName") for c in doc.get("containers") or [] if c.get("backendId") == "openshell"
             and re.fullmatch(re.escape(session_key) + r"(:workspace:[0-9a-f]{32})?", str(c.get("sessionKey")))]
    if len(names) > 1 or names and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,60}", str(names[0])):
        raise Problem("OpenClaw names more than one sandbox for this session")
    return names[0] if names else None


def _gone(rec: dict, name: str, env: dict) -> bool:
    code, out, err = _ask([rec["openshell"], "sandbox", "get", name, "-o", "json"], env)
    return bool(code) and "not found" in (out + err).lower()  # any other failure says nothing


def delete(rec: dict, name: str, env: dict, wait: float = 8) -> None:
    _ask([rec["openshell"], "sandbox", "delete", name], env)
    end = time.monotonic() + wait
    while not _gone(rec, name, env):
        if time.monotonic() > end:
            raise Problem(f"OpenShell did not confirm that the sandbox {name} is deleted; to do it yourself: openshell sandbox delete {name}")
        time.sleep(0.5)


def discard(root, session: dict, env: dict) -> str | None:
    """The sandbox of a run that TaskRail could not finish. Its files are not used. Text when it may still be there."""
    try:
        rec = load(root)
        if not rec:
            return "isolation is not set up any more, so TaskRail cannot delete the sandbox of the earlier run"
        name = _sandbox_of(session["key"], _launcher(root, session.get("launcher")), env)
        if name and not _gone(rec, name, env):
            delete(rec, name, env)
    except (Exception, SystemExit) as exc:
        return str(exc) or type(exc).__name__
    return None


LINE = r"^\[(\d+(?:\.\d+)?)\] \[sandbox\] \[OCSF ?\] \[ocsf\] "  # from the start of the line: a name chosen in the sandbox cannot pass for an entry
DENIED = re.compile(LINE + r"NET:OPEN \[\w+\] DENIED (.+?)\((\d+)\) -> (\S+)(.*)")
DENIED_REQUEST = re.compile(LINE + r"HTTP:\w+ \[\w+\] DENIED (\S+ \S+)(.*)")
LOADED = re.compile(LINE + r"CONFIG:LOADED .*\[(?:policy_)?hash:([0-9a-f]{16,64})\]", re.M)


def denials(log: str) -> list[dict]:
    """Refused connections, and refused requests on allowed connections, in OpenShell's own log. File refusals are not in that log (0.1.12), so none can be listed here."""
    out = []
    for line in log.splitlines():
        m = DENIED.search(line)
        if m:
            why = re.search(r"\[reason:([^\]]+)\]", m.group(5))
            out.append({"time": float(m.group(1)), "program": m.group(2), "to": m.group(4), "reason": why.group(1) if why else None})
        elif m := DENIED_REQUEST.search(line):
            why = re.search(r"reason=([^\]]+)\]", m.group(3))
            out.append({"time": float(m.group(1)), "program": None, "to": m.group(2), "reason": why.group(1) if why else None})
    return out


def _plain(rel: str) -> bool:
    """A file name that means the same on every system, and nothing that Git or TaskRail on this machine would act on."""
    for part in rel.split("/"):
        p = part.casefold()
        if not p or p != p.rstrip(". ") or re.search(r'[\x00-\x1f\x7f\\:*?"<>|]', p) or p.startswith("git~") or p in (".git", ".taskrail") or re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", p):
            return False
    return True


def declared(wanted: list[str], base: Path) -> list[str]:
    clean = [str(PurePosixPath(os.path.normpath(w).replace("\\", "/"))) for w in wanted]
    for c in clean:
        if c.startswith("-") or not _plain(c) or not _straight(base, c):
            raise Problem(f"the declared file {c} is a link, lies outside the project, is TaskRail or Git data, or has a name that is not possible on every system")
    return clean


def _take(rec: dict, name: str, wanted: list[str], into: Path, env: dict) -> tuple[list[dict], list[str]]:
    """Copy the declared files out. The sandbox is not trusted: only regular files under a declared name, never a link, up to a size limit."""
    clean = declared(wanted, into)
    inside = [rec["openshell"], "sandbox", "exec", name, "--no-tty", "--no-login-shell", "--timeout", "60", "--workdir", REMOTE, "--"]
    listed = _ask([*inside, "ls", "-d", "--", *clean], env)[1].splitlines()
    there = [c for c in clean if c in listed]
    if not there:
        return [], clean
    code, raw, _ = _run([*inside, "tar", "cf", "-", "--", *there], env, 90)
    if code or raw[-1024:].strip(b"\0") or len(raw) < 1024:  # an archive ends with two empty blocks
        raise Problem("the files did not come out of the sandbox completely")
    files: dict[str, bytes] = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as t:
            for m in t:
                rel = m.name[2:] if m.name.startswith("./") else m.name
                if m.isfile() and not m.issparse() and _plain(rel) and any(rel == c or rel.startswith(c + "/") for c in clean) and rel.casefold() not in {f.casefold() for f in files}:
                    files[rel] = t.extractfile(m).read()
                elif not m.isdir():
                    raise Problem(f"the sandbox offered something that is not a plain declared file: {rel[:80]}")
    except tarfile.TarError:
        raise Problem("the files in the sandbox could not be read") from None
    back = []
    for rel, data in sorted(files.items()):
        target = into / rel
        if not _straight(into, rel) or target.is_dir():
            raise Problem(f"{rel} cannot be written into the project")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        back.append({"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    for rel in rec["inputs"]:  # deleted by the worker inside a declared folder
        if rel.casefold() not in {f.casefold() for f in files} and any(rel.startswith(c + "/") and any(f.startswith(c + "/") for f in files) for c in clean):
            (into / rel).unlink(missing_ok=True)
    return back, [c for c in clean if not any(b["path"] == c or b["path"].startswith(c + "/") for b in back)]


def collect(root, into: Path, task: dict, rec: dict, session_key: str, run_id: str, run_dir: Path, times: tuple[str, str], env: dict) -> str | None:
    """Called when the worker's session is closed. Writes the evidence (isolation.json, openshell.log), brings the declared files back, deletes the
    sandbox. Text when the sandbox may still be there; every other problem is in the record, where it keeps the task from being verified."""
    out: dict[str, Any] = {"version": 1, "task": task["id"], "run": run_id, "session": session_key, "agent": rec["agent"], "started": times[0], "ended": times[1], "sandbox": None,
                           "policy": {"file_sha256": rec["policy_sha"], "expected_hash": rec["policy_hash"], "hash": None}, "inputs": rec["inputs"], "refused_connections": [],
                           "refused_files": "not in OpenShell's log; unknown here", "brought_back": [], "missing": [], "deleted": False, "problems": []}
    left = name = None
    try:
        launcher = rec["launcher"]
        name = _sandbox_of(session_key, launcher, env)
        if not name:
            raise Problem("OpenClaw knows no sandbox for the worker's session, so it cannot be confirmed that anything ran in one")
        code, text, err = _ask([rec["openshell"], "sandbox", "get", name, "-o", "json"], env)
        if code and "not found" in (text + err).lower():
            name = None
            raise Problem("the worker's sandbox does not exist in OpenShell; if OpenClaw could not make it, the reason is in OpenClaw's gateway log")
        got = json.loads(text[text.index("{"):])
        policy = _json([rec["openshell"], "policy", "get", name, "--full", "-o", "json"], env, "OpenShell does not show the policy")
        out["sandbox"] = {"name": name, "id": got.get("id"), "created": got.get("created_at"), "image_set_up": rec["image"]}
        out["versions"] = {k: _ask([*v, "--version"], env)[1].strip().splitlines()[-1:] for k, v in (("openshell", [rec["openshell"]]), ("openclaw", launcher))}
        out["policy"].update(hash=policy.get("hash"), effective=policy.get("policy"))
        code, log, _ = _ask([rec["openshell"], "logs", name, "-n", str(LOG_LINES), "--source", "sandbox"], env)
        (run_dir / "openshell.log").write_text(log, encoding="utf-8")
        out["log_sha256"] = hashlib.sha256((run_dir / "openshell.log").read_bytes()).hexdigest()
        loaded = {h for _, h in LOADED.findall(log)}
        out["refused_connections"] = denials(log)
        if code or not loaded or log.count("\n") >= LOG_LINES:
            out["problems"].append("OpenShell's log of this sandbox is missing or incomplete")
        if policy.get("hash") != rec["policy_hash"] or any(not rec["policy_hash"].startswith(h) for h in loaded):
            out["problems"].append("the sandbox ran with another policy than the one set up")
        if not out["problems"]:
            out["brought_back"], out["missing"] = _take(rec, name, task["deliverables"], into, env)
    except (Exception, SystemExit) as exc:  # whatever it is: the sandbox is still deleted and the record still written
        out["problems"].append(str(exc) or type(exc).__name__)
    if name:
        try:
            delete(rec, name, env)
            out["deleted"] = True
        except (Exception, SystemExit) as exc:
            left = str(exc) or type(exc).__name__
    path = run_dir / "isolation.json"
    path.write_text(json.dumps(out, indent=2, sort_keys=True), encoding="utf-8")
    task["execution"]["isolation"] = {"run": run_id, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    print(line(out))
    return left


def line(out: dict) -> str:
    """For the person. Names in it come from the sandbox, so nothing in them may steer a terminal."""
    return _safe(_line(out))


def _safe(text: str) -> str:
    return re.sub(r"[^\x20-\x7e]", "?", text)[:1500]


def _line(out: dict) -> str:
    if out["problems"]:
        return "Isolation NOT confirmed: " + "; ".join(out["problems"])
    no = [f"{r['program'].rsplit('/', 1)[-1]} to {r['to']}" if r["program"] else r["to"] for r in out["refused_connections"]]
    return (f"Isolation: worked in OpenShell sandbox {out['sandbox']['name']}, policy {out['policy']['hash'][:12]}. Refused by OpenShell, from its log: "
            + (f"{len(no)} ({', '.join(dict.fromkeys(no))})" if no else "none") + ". Taken back: " + (", ".join(b["path"] for b in out["brought_back"]) or "nothing")
            + (f". Not there: {', '.join(out['missing'])}" if out["missing"] else "") + (". Sandbox deleted." if out["deleted"] else "."))


def judge(root, task: dict, check: dict) -> dict:
    """The isolation check. pass means: the last run's sandbox had exactly this policy, and the declared files are still the ones taken out of it."""
    from .verify import _read
    res = {"name": check.get("name") or NAME, "type": "isolation", "policy_hash": check.get("policy_hash")}
    last, noted = (task.get("execution") or {}).get("last_run") or {}, (task.get("execution") or {}).get("isolation") or {}

    def no(why: str) -> dict:
        return {**res, "status": "fail", "reason": why}
    if not last or noted.get("run") != last.get("id"):
        return no("there is no isolation record for the last worker run")
    path = Path(root) / ".taskrail" / "task-artifacts" / task["id"] / "artifacts" / str(last["id"]) / "isolation.json"
    out = _read(path)
    if not out or hashlib.sha256(path.read_bytes()).hexdigest() != noted.get("sha256"):
        return no("the isolation record is missing or was changed after the run")
    try:
        if out["problems"]:
            return no("; ".join(out["problems"]))
        if out["run"] != last["id"] or out["task"] != task["id"] or not out["sandbox"]["id"] or out["policy"]["hash"] != check.get("policy_hash"):
            return no("the isolation record belongs to another run or policy")
        log = path.with_name("openshell.log")
        if not log.is_file() or hashlib.sha256(log.read_bytes()).hexdigest() != out["log_sha256"]:
            return no("OpenShell's log is missing or was changed after the run")
        if out["missing"] or not out["brought_back"]:
            return no("not delivered from the sandbox: " + ", ".join(out["missing"] or ["nothing came back"]))
        for b in out["brought_back"]:
            f = Path(root) / b["path"]
            if not f.is_file() or f.is_symlink() or hashlib.sha256(f.read_bytes()).hexdigest() != b["sha256"]:
                return no(f"{b['path']} is not the file that came out of the sandbox")
        back = {b["path"].casefold() for b in out["brought_back"]}
        for d in declared(task.get("deliverables") or [], Path(root)):
            for f in (Path(root) / d).rglob("*"):
                rel = f.relative_to(root).as_posix()
                if (f.is_symlink() or not f.is_dir()) and rel.casefold() not in back and "/__pycache__/" not in rel:  # Python writes these when a check imports a file
                    return no(f"{_safe(rel)} is in a declared folder but did not come out of the sandbox")
    except (KeyError, TypeError, AttributeError):
        return no("the isolation record is incomplete")
    except Problem as exc:
        return no(str(exc))
    return {**res, "status": "pass", "sandbox": out["sandbox"]["name"], "refused_connections": len(out["refused_connections"]), "evidence": str(path),
            "note": "Says where the worker's commands ran and that the files came from there. It does not say that the run was secure. The other checks run on this machine, not in the sandbox."}


# ---------------------------------------------------------------- `taskrail isolate`
def add_arguments(p) -> None:
    p.add_argument("--agent", default="boxed", help="Name of the OpenClaw agent that works in the sandbox; made if it does not exist (default: boxed).")
    p.add_argument("--policy", help="OpenShell policy file (YAML). TaskRail keeps its own copy.")
    p.add_argument("--image", help="Container image for the sandbox, as OpenShell's --from takes it.")
    p.add_argument("--openshell", default="openshell", metavar="PROGRAM", help="The openshell program (default: openshell).")
    p.add_argument("--always", action="store_true", help="Every task of this project needs isolation, not only those that ask for it.")
    p.add_argument("--check", action="store_true", help="Change nothing; say whether an isolated worker could start now.")
    p.add_argument("--off", action="store_true", help="Remove the setup. Tasks made with isolation are refused then; others run without it.")
    p.add_argument("--yes", action="store_true", help="Do not ask for confirmation.")


def measure(rec: dict, env: dict) -> str:
    """The hash OpenShell gives this policy, from an empty sandbox that is deleted at once. It also shows that OpenShell works here."""
    name = "tr-setup-" + uuid.uuid4().hex[:8]  # OpenShell allows 19 characters
    code, out, err = _ask([rec["openshell"], "sandbox", "create", "--name", name, "--from", rec["image"], "--policy", rec["policy"], "--no-auto-providers", "--detach", "--", "sleep", "60"], env, 300)
    try:
        if code:
            raise Problem("OpenShell could not start a sandbox: " + " ".join((err or out).split())[-300:])
        got = _json([rec["openshell"], "policy", "get", name, "--full", "-o", "json"], env, "OpenShell does not show the policy")
        if (got.get("policy") or {}).get("landlock", {}).get("compatibility") != "hard_requirement":
            raise Problem("the policy must say `landlock: {compatibility: hard_requirement}`: without it OpenShell may run without file rules")
        if not re.fullmatch(r"[0-9a-f]{16,64}", str(got.get("hash"))):
            raise Problem("OpenShell gives no policy hash")
        return got["hash"]
    finally:
        delete(rec, name, env)


def settings(rec: dict) -> dict:
    return {"agents": {"entries": {rec["agent"]: {"workspace": rec["inbox"], "sandbox": {"mode": "all", "backend": "openshell", "scope": "session", "workspaceAccess": "rw"},
                                                  "tools": {"elevated": {"enabled": False}, "sandbox": {"tools": {"allow": list(INSIDE)}}}}}},
            "plugins": {"entries": {"openshell": {"enabled": True, "config": {"from": rec["image"], "mode": "remote", "command": rec["openshell"], "policy": rec["policy"],
                                                                              "autoProviders": False, "providers": []}}}}}


def command(args) -> int:
    root = Path.cwd()
    env = boundary.child_env("worker")
    if args.check:
        rec = load(root)
        try:
            if not rec or rec.get("unfinished"):
                raise Problem("isolation is not set up for this project" + (", the last setup did not finish" if rec else ""))
            confirm(rec, _launcher(root), env)
        except (Problem, OSError) as exc:
            print(f"An isolated worker could NOT start: {exc}")
            return 1
        print(f"An isolated worker can start: OpenClaw agent '{rec['agent']}' in OpenShell, policy {rec['policy_hash'][:12]}" + (", for every task." if rec["always"] else ", for tasks that ask for it."))
        return 0
    boundary.require_authority("taskrail isolate")
    if args.off:
        shutil.rmtree(folder(root), ignore_errors=True)
        print("Removed. Tasks made with isolation are refused until you set it up again; new tasks run without it. OpenClaw's settings were not changed.")
        return 0
    if not args.policy or not args.image:
        raise SystemExit("Name the policy and the image: taskrail isolate --policy FILE --image IMAGE. See taskrail isolate --help")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,30}", args.agent):
        raise SystemExit("--agent takes a short name of small letters, digits, - and _.")
    program = boundary.which(args.openshell)
    if not program:
        raise SystemExit(f"The openshell program was not found: {args.openshell}. Nothing was changed.")
    here, source = folder(root), Path(args.policy).read_bytes()
    rec = {"project": authorization._project(root), "agent": args.agent, "policy": str(here / "policy.yaml"), "policy_sha": hashlib.sha256(source).hexdigest(), "policy_hash": "", "image": args.image,
           "inbox": str(here / "inbox"), "openshell": os.path.abspath(program), "always": bool(args.always)}
    try:
        launcher = _launcher(root)
        agents = _ask([*launcher, "config", "get", "agents.entries", "--json"], env)[1]
        known = json.loads(agents[agents.index("{"):]) if "{" in agents else {}
        mine = (known.get(args.agent) or {}).get("workspace") if isinstance(known, dict) else None
        if mine and os.path.realpath(mine) != os.path.realpath(rec["inbox"]):
            raise Problem(f"OpenClaw already has an agent '{args.agent}' with another folder; choose another name with --agent")
        now = _ask([*launcher, "config", "get", "plugins.entries.openshell.config.policy"], env)
        other = now[1].strip().splitlines()[-1].strip("\"' ") if now[0] == 0 and now[1].strip() else ""
        if other and os.path.realpath(other) != os.path.realpath(rec["policy"]):
            raise Problem(f"OpenClaw's OpenShell plugin already uses another policy ({other}), and it has only one for all agents; remove that setting first if you want this one")
        print(f"TaskRail will set up isolation for {root}:")
        print(f"  1. Keep a copy of the policy: {rec['policy']}")
        print("  2. Start one empty OpenShell sandbox with it, read back the policy that is really in force, and delete it.")
        print(f"  3. Change OpenClaw's settings: an agent '{args.agent}' whose commands run only in OpenShell (image {args.image}), with no tool that acts outside it. OpenShell attaches no credentials; what is in the files of a task does go in.")
        print("  4. " + ("Every task of this project then needs this isolation." if args.always else "Tasks made with `--isolation openshell` then run only this way; other tasks run as before."))
        print("  A restart of OpenClaw's gateway may be needed. TaskRail does not do that.")
        if not args.yes and authorization.ask("Continue? [y/N] ") not in ("y", "yes"):
            print("Nothing was changed.")
            return 1
        for d in (here.parent.parent, here.parent, here, here / "inbox"):  # the first is TaskRail's own folder, which also holds your permissions
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
        if open_folder(rec["policy"]):
            raise Problem(f"other users can write to {open_folder(rec['policy'])}, and OpenClaw refuses a policy below such a folder. Close it: chmod go-w {open_folder(rec['policy'])}")
        (here / "setup.json").write_text(json.dumps({**rec, "unfinished": True, "always": rec["always"] or (load(root) or {}).get("always", False)}), encoding="utf-8")  # until this ends well, nothing isolated may start
        Path(rec["policy"]).write_bytes(source)
        os.chmod(rec["policy"], 0o600)
        rec["policy_hash"] = measure(rec, env)
        if not mine:
            code, out, err = _ask([*launcher, "agents", "add", args.agent, "--workspace", rec["inbox"], "--non-interactive", "--json"], env, 120)
            if code:
                raise Problem("OpenClaw could not add the agent: " + " ".join((err or out).split())[-300:])
        patch = here / "openclaw-settings.json"
        patch.write_text(json.dumps(settings(rec), indent=2), encoding="utf-8")
        code, out, err = _ask([*launcher, "config", "patch", "--file", str(patch)], env, 120)
        if code:
            raise Problem("OpenClaw did not accept the settings: " + " ".join((err or out).split())[-300:])
        confirm(rec, launcher, env)
    except (Problem, OSError, ValueError) as exc:
        raise SystemExit(f"Isolation is NOT set up: {exc}") from None
    (here / "setup.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    print(f"Done. Policy in force: {rec['policy_hash']}. Look at it at any time: taskrail isolate --check")
    return 0
