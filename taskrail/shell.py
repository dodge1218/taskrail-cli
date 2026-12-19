"""Locate a real POSIX bash. On Windows, `bash` on PATH is often C:\\Windows\\System32\\bash.exe, the WSL launcher: with no distro installed it
prints a UTF-16 "no installed distributions" message and exits 1, so commands silently fail. Prefer Git for Windows' bash and never accept the launcher."""
from __future__ import annotations

import os, pathlib, shutil, sys


def _is_wsl_launcher(p):
    q = str(p).replace("/", "\\").lower()
    return q.endswith("\\system32\\bash.exe") or "\\windowsapps\\" in q or q.endswith("\\sysnative\\bash.exe")


def find_bash():
    """Path to a usable bash, or None. $TASKRAIL_BASH overrides. Never returns the Windows WSL launcher."""
    env = os.environ.get("TASKRAIL_BASH")
    if env and pathlib.Path(env).is_file():
        return env
    if sys.platform != "win32":
        return shutil.which("bash")
    cands = []
    git = shutil.which("git")
    if git:
        g = pathlib.Path(git).resolve()
        for up in (g.parent.parent, g.parent.parent.parent):  # ...\Git\cmd\git.exe or ...\Git\mingw64\bin\git.exe
            cands += [up / "bin" / "bash.exe", up / "usr" / "bin" / "bash.exe"]
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LocalAppData")):
        if root:
            cands += [pathlib.Path(root) / "Git" / "bin" / "bash.exe", pathlib.Path(root) / "Programs" / "Git" / "bin" / "bash.exe"]
    found = shutil.which("bash")
    if found:
        cands.append(pathlib.Path(found))
    for c in cands:
        if c.is_file() and not _is_wsl_launcher(c):
            return str(c)
    return None


def run_tree(argv, *, input=None, cwd=None, env=None, timeout=None, shell=False, on_start=None):
    """subprocess.run that, on timeout, kills the WHOLE process tree and returns promptly (then raises TimeoutExpired).
    Plain subprocess.run kills only the direct child: a grandchild keeps the output pipes open, so on Windows the caller
    blocks until it exits, and on POSIX the grandchild is orphaned and keeps running (and spending)."""
    import signal, subprocess
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", cwd=cwd, env=env, shell=shell, **kw)
    if on_start:
        on_start(proc.pid)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)

