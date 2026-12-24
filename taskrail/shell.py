"""Locate a real POSIX bash. On Windows, `bash` on PATH is often C:\\Windows\\System32\\bash.exe, the WSL launcher: with no distro installed it
prints a UTF-16 "no installed distributions" message and exits 1, so commands silently fail. Prefer Git for Windows' bash and never accept the launcher."""
from __future__ import annotations

import contextlib
import os
import re, pathlib, sys

from . import boundary


def _is_wsl_launcher(p):
    q = str(p).replace("/", "\\").lower()
    return q.endswith("\\system32\\bash.exe") or "\\windowsapps\\" in q or q.endswith("\\sysnative\\bash.exe")


def find_bash():
    """Path to a usable bash, or None. $TASKRAIL_BASH overrides. Never returns the Windows WSL launcher."""
    env = os.environ.get("TASKRAIL_BASH")
    if env and pathlib.Path(env).is_file():
        return env
    if sys.platform != "win32":
        return boundary.which("bash")
    cands = []
    git = boundary.which("git")
    if git:
        g = pathlib.Path(git).resolve()
        for up in (g.parent.parent, g.parent.parent.parent):  # ...\Git\cmd\git.exe or ...\Git\mingw64\bin\git.exe
            cands += [up / "bin" / "bash.exe", up / "usr" / "bin" / "bash.exe"]
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LocalAppData")):
        if root:
            cands += [pathlib.Path(root) / "Git" / "bin" / "bash.exe", pathlib.Path(root) / "Programs" / "Git" / "bin" / "bash.exe"]
    found = boundary.which("bash")
    if found:
        cands.append(pathlib.Path(found))
    for c in cands:
        if c.is_file() and not _is_wsl_launcher(c):
            return str(c)
    return None


def group_kwargs():
    """Popen kwargs that put the child in its own process group, so kill_tree() can stop it and every descendant."""
    import subprocess
    return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}


def kill_tree(proc, grace=1.0):
    """Stop a child started with group_kwargs() and all its descendants. Windows: taskkill /T (killing only a .cmd shim's
    cmd.exe would leave node running). POSIX: SIGTERM to the group, then SIGKILL after `grace` seconds."""
    import signal, subprocess
    if proc.poll() is not None and os.name == "nt":
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except OSError:
                break
            try:
                proc.wait(timeout=grace)
                break
            except subprocess.TimeoutExpired:
                continue
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


# A Windows drive path with backslashes (C:\Python\python.exe, "D:\work\x"). bash reads those backslashes as escapes, so
# such a command was written for cmd.exe and keeps running there.
_WIN_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\")


def _cmd_shim(command):
    """True when the command's program resolves (as cmd.exe would, through PATHEXT) to a .cmd/.bat shim. bash cannot run a
    shim by its bare name and would run something else or nothing (e.g. `python` -> python.cmd here, Store stub in bash)."""
    m = re.match(r'\s*(?:"([^"]+)"|(\S+))', command)
    prog = (m.group(1) or m.group(2)) if m else ""
    if not prog or "/" in prog or prog.lower().endswith((".exe", ".com")):
        return False
    found = boundary.which(prog)
    return bool(found) and found.lower().endswith((".cmd", ".bat"))


def check_shell(command=None):
    """(argv prefix, label) for running a command string TaskRail was given (acceptance checks, worker commands, notification
    hooks). Windows: Git bash when available, the same executor the router and guarded steps use, so one command means the
    same thing everywhere; cmd.exe when no bash exists (issue #5) or when the command contains a Windows drive path with
    backslashes (written for cmd.exe; bash would eat the backslashes) or whose program is a .cmd/.bat shim (bash cannot
    run those by name). POSIX: /bin/sh, unchanged.
    TASKRAIL_SHELL=cmd forces cmd.exe on Windows (for command strings written for cmd); TASKRAIL_SHELL=bash forces bash."""
    want = (os.environ.get("TASKRAIL_SHELL") or "").strip().lower()
    if os.name == "nt":
        native = want != "bash" and command is not None and (bool(_WIN_PATH.search(command)) or _cmd_shim(command))
        bash = find_bash() if want != "cmd" and not native else None
        if bash:
            return [bash, "-c"], "bash"
        return None, "cmd.exe"
    if want == "bash":
        bash = find_bash()
        if bash:
            return [bash, "-c"], "bash"
    return None, "sh"


def shell_argv(command):
    """(argv_or_string, shell_flag, label) to pass to Popen/run_tree for a command string."""
    prefix, label = check_shell(command)
    return (prefix + [command], False, label) if prefix else (command, True, label)


def run_check(command, *, cwd=None, timeout=None, env=None, input=None, reap="always", role="check"):
    """Run one check command string; the whole tree is stopped on timeout and leftovers on exit (reap="always").
    The environment is the check role's (signing credentials removed); a caller's env is filtered the same way.
    Returns (CompletedProcess, shell label)."""
    from . import boundary
    argv, flag, label = shell_argv(command)
    env = boundary.child_env(role, base=env)
    return run_tree(argv, input=input, cwd=cwd, env=env, timeout=timeout, shell=flag, reap=reap), label


def run_tree(argv, *, input=None, cwd=None, env=None, timeout=None, shell=False, on_start=None, reap="always"):
    """subprocess.run with lifecycle enforcement: nothing the command started outlives it (see taskrail/proctree.py).

    On timeout every descendant is stopped, including ones that left the process group (setsid, double fork), and
    TimeoutExpired is raised with the output collected so far. When the command exits by itself:
      reap="always"   (workers, checks, hooks) anything it left running is stopped as well, and listed in `.leftover`.
      reap="timeout"  (model tool calls, which may start a dev server on purpose) leftovers are listed, not stopped.
    The owner can set TASKRAIL_KEEP_BACKGROUND=1 to get reap="timeout" everywhere.
    The result also carries `.containment`: "job-object" (Windows), "subreaper" (Linux) or "process-group" (weaker:
    a double-forked process can escape). This is lifecycle enforcement, not a sandbox.
    Calls from several threads run one after another on Linux (see proctree.exclusive); each timeout starts when its command starts."""
    from . import proctree
    with proctree.exclusive(), _sigterm_unwinds():
        return _run_tree(argv, input, cwd, env, timeout, shell, on_start, reap)


@contextlib.contextmanager
def _sigterm_unwinds():
    """While a command runs, SIGTERM ends TaskRail through the normal cleanup (as Ctrl-C does), so that the command is stopped too."""
    import signal, threading
    if os.name == "nt" or threading.current_thread() is not threading.main_thread() or signal.getsignal(signal.SIGTERM) is not signal.SIG_DFL:
        yield
        return
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)


def _run_tree(argv, input, cwd, env, timeout, shell, on_start, reap):
    import subprocess, time
    from . import proctree
    if not shell:
        boundary.check_batch_arguments(argv)
    if (os.environ.get("TASKRAIL_KEEP_BACKGROUND") or "").strip().lower() in ("1", "true", "yes"):
        reap = "timeout"
    tree = proctree.Tree()
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env, shell=shell,
                            **tree.popen_kwargs())
    try:
        tree.attach(proc)
        if on_start:
            on_start(proc.pid)
        deadline = None if timeout is None else time.monotonic() + timeout
        leftover, out, err = [], "", ""
        while True:
            step = 0.25 if deadline is None else max(0.0, min(0.25, deadline - time.monotonic()))
            try:
                out, err = proc.communicate(input=input, timeout=step)
                break
            except subprocess.TimeoutExpired:
                input = None  # already handed over; communicate() must not be given it twice
                timed_out = deadline is not None and time.monotonic() >= deadline
                held = proc.poll() is not None  # the command exited, but something it started still holds its output pipes
                if not timed_out and not (held and reap == "always"):
                    continue
                leftover = tree.kill()
                try:
                    out, err = proc.communicate(timeout=10)
                except subprocess.TimeoutExpired as late:  # a process that could not be found (containment "process-group") still holds the pipes
                    out, err = (x.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n") if isinstance(x, bytes) else x or "" for x in (late.stdout, late.stderr))
                    leftover = leftover + [{"pid": None, "name": "not found, still holds the output"}]
                if timed_out:
                    exc = subprocess.TimeoutExpired(argv, timeout, output=out, stderr=err)
                    exc.leftover, exc.containment = leftover, tree.containment
                    raise exc
                break
        if not leftover:
            leftover = tree.survivors()
            if leftover and reap == "always":
                tree.kill()
        done = subprocess.CompletedProcess(argv, proc.returncode, out, err)
        done.leftover, done.leftover_stopped, done.containment = leftover, bool(leftover) and reap == "always" and all(x["pid"] for x in leftover), tree.containment
        return done
    except (KeyboardInterrupt, SystemExit):  # the run is being stopped: nothing it started stays behind
        tree.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=10)
        raise
    finally:
        tree.close()
