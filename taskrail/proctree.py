"""Track and stop everything a launched process started (stdlib only).

Killing a process group is not enough: a child that calls setsid() (or double-forks) leaves the group and survives the
kill, so a worker could outlive its time limit. `Tree` uses the strongest mechanism the platform offers:

  Windows   a Job Object. The process is created suspended, put in the job, then resumed, so every descendant is in the
            job from its first instruction. TerminateJobObject stops them all. A process cannot leave the job.
  Linux     this process becomes a "child subreaper" (prctl): orphaned descendants are re-parented to it instead of to
            init, so they stay findable. Descendants are found in /proc, frozen (SIGSTOP), then killed.
  other     (macOS, BSD) the process group plus the descendants `ps` still links to the process. A double-forked
            process whose parent already exited is NOT found. `containment` says "process-group" so callers can report it.

Limits on every platform: a process started by SOMETHING ELSE at the worker's request (a system service, a scheduler,
a container daemon, ssh to another host) is not a descendant and is not stopped. This is lifecycle enforcement for
ordinary and careless workers, not containment of a hostile one; that needs a container, a cgroup or a VM.
"""
from __future__ import annotations

import calendar
import contextlib
import os
import re
import signal
import subprocess
import sys
import threading
import time

WINDOWS = os.name == "nt"
LINUX = sys.platform.startswith("linux")

_subreaper: bool | None = None


def _enable_subreaper() -> bool:
    """Make this process adopt its orphaned descendants (Linux >= 3.4). Idempotent. Lasts for the life of this process."""
    global _subreaper
    if _subreaper is None:
        _subreaper = False
        if LINUX:
            try:
                import ctypes
                libc = ctypes.CDLL(None, use_errno=True)
                _subreaper = libc.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
            except Exception:
                _subreaper = False
    return _subreaper


PS = ("/bin/ps", "/usr/bin/ps")  # fixed places, never PATH: a worker may be able to write to a folder in it. Tests replace this value


def taskkill(pid: int) -> None:
    """Windows: stop a process and its children. The program comes from the system folder as Windows itself names it, not from PATH or a variable,
    and gets none of this process's environment."""
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    if ctypes.WinDLL("kernel32").GetSystemDirectoryW(buf, 1024):
        with contextlib.suppress(OSError, subprocess.SubprocessError):  # the caller goes on to end the process itself
            subprocess.run([os.path.join(buf.value, "taskkill.exe"), "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=20, cwd=buf.value,
                           creationflags=subprocess.CREATE_NO_WINDOW, env={"SystemRoot": os.path.dirname(buf.value), "PATH": buf.value})


def _ps(*args: str) -> str:
    """Output of `ps`, "" when it cannot be run. One -o per column: BSD ps takes everything after the first "=" as that column's title.
    Fixed language and time zone: `started` compares times read by processes whose settings may differ."""
    program = next((p for p in PS if os.path.isfile(p)), None)
    if not program:
        return ""
    try:
        return subprocess.run([program, *args], capture_output=True, text=True, errors="replace", timeout=10, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"}).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _proc_table() -> dict[int, tuple[int, int, int, str, str]]:
    """{pid: (ppid, pgid, sid, state, name)} for every visible process (POSIX)."""
    table: dict[int, tuple[int, int, int, str, str]] = {}
    if LINUX:
        try:
            names = os.listdir("/proc")
        except OSError:
            return table
        for name in names:
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/stat", "rb") as f:
                    data = f.read().decode("utf-8", "replace")
            except OSError:
                continue  # exited while we were reading
            lp, rp = data.find("("), data.rfind(")")
            rest = data[rp + 2:].split()
            try:
                table[int(name)] = (int(rest[1]), int(rest[2]), int(rest[3]), rest[0], data[lp + 1:rp])
            except (IndexError, ValueError):
                continue
        return table
    for line in _ps("-ax", *(x for k in ("pid", "ppid", "pgid", "state", "comm") for x in ("-o", k + "="))).splitlines():
        parts = line.split(None, 4)
        try:
            table[int(parts[0])] = (int(parts[1]), int(parts[2]), 0, parts[3][:1], parts[4] if len(parts) > 4 else "")
        except (IndexError, ValueError):
            continue
    return table


def started(pid: int) -> str | None:
    """When process `pid` started, as an opaque text; None if it is gone or this cannot be read. With the pid it identifies one process."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            t = [wintypes.FILETIME() for _ in range(4)]
            ok = k.GetProcessTimes(h, *(ctypes.byref(x) for x in t))
            k.CloseHandle(h)
            return f"{t[0].dwHighDateTime}.{t[0].dwLowDateTime}" if ok else None
        if LINUX:
            with open(f"/proc/{int(pid)}/stat", "rb") as f:
                return f.read().rpartition(b")")[2].split()[19].decode()
        return _ps("-o", "lstart=", "-p", str(int(pid))).strip() or None
    except (OSError, ValueError, IndexError):
        return None


def gone(pid: int, since: str | None) -> bool:
    """True only if the process `pid` that started at `since` (from started()) has certainly ended. False whenever that cannot be established."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such process; anything else (access denied) says nothing
        code = wintypes.DWORD()
        ended = bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value != 259  # it ended, but somebody still holds a handle
        k.CloseHandle(h)
        if ended:
            return True
    else:
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        if LINUX:
            try:
                with open(f"/proc/{int(pid)}/stat", "rb") as f:
                    if f.read().rpartition(b")")[2].split()[0] in (b"Z", b"X"):  # ended, not yet collected by its parent
                        return True
            except (OSError, IndexError):
                pass
        elif re.fullmatch(r"Z\S*", _ps("-o", "state=", "-p", str(int(pid))).strip()):
            return True
    now = started(pid)
    if os.name == "nt" or LINUX:
        return bool(since and now and now != since)  # the number belongs to another process now
    try:  # the text of `ps`: only two times that can be read, and lie apart (BSD moves them with the clock), show another process
        a, b = (calendar.timegm(time.strptime(x or "", "%a %b %d %H:%M:%S %Y")) for x in (since, now))
    except (ValueError, TypeError):
        return False
    return abs(a - b) > 5


_ONE_AT_A_TIME = threading.RLock()


def exclusive():
    """Held while a tree runs. On Linux orphans of every tree are re-parented to this one process, so two trees running at the same moment
    cannot be told apart and stopping one would stop the other; they take turns. Elsewhere trees are separate and nothing waits."""
    return _ONE_AT_A_TIME if sys.platform.startswith("linux") else contextlib.nullcontext()


class Tree:
    """One launched process and everything it starts. Create it BEFORE Popen, pass popen_kwargs(), then attach(proc)."""

    def __init__(self) -> None:
        self.pid: int | None = None
        self.proc = None
        self._job = None
        self._pre: set[int] = set()
        self._me = os.getpid()
        if WINDOWS:
            self.containment = "process-tree"
        elif _enable_subreaper():
            self.containment = "subreaper"
            self._pre = {p for p, row in _proc_table().items() if row[0] == self._me}
        else:
            self.containment = "process-group"

    # ------------------------------------------------------------------ launch
    def popen_kwargs(self) -> dict:
        if WINDOWS:
            self._job = _win_create_job()
            flags = subprocess.CREATE_NEW_PROCESS_GROUP
            if self._job:
                flags |= 0x00000004  # CREATE_SUSPENDED: nothing runs until the process is inside the job
            return {"creationflags": flags}
        return {"start_new_session": True}

    def attach(self, proc) -> None:
        self.proc, self.pid = proc, proc.pid
        if WINDOWS and self._job:
            ok = _win_assign(self._job, proc)
            if not _win_resume(proc):
                proc.kill()
                raise OSError("could not resume the launched process")
            if ok:
                self.containment = "job-object"
            else:
                _win_close(self._job)
                self._job = None

    # ------------------------------------------------------------------ inspect
    def _live(self) -> dict[int, str]:
        """{pid: name} of every live process in the tree, the launched process included."""
        if WINDOWS:
            if self._job:
                return {p: _win_name(p) for p in _win_job_pids(self._job)}
            return {self.pid: ""} if self.proc is not None and self.proc.poll() is None else {}
        exited: set[int] = set()
        while True:  # a process found exited may have started another one after the list of processes was read: look again
            live, gone = self._scan()
            if gone <= exited or len(exited) > 1000:
                return live
            exited |= gone

    def _scan(self) -> tuple[dict[int, str], set[int]]:
        """One reading of the process table: ({pid: name} still running, pids that have exited)."""
        table = _proc_table()
        if not table:
            return self._group(), set()
        kids: dict[int, list[int]] = {}
        for p, row in table.items():
            kids.setdefault(row[0], []).append(p)
        roots = {self.pid}
        roots |= {p for p, row in table.items() if row[1] == self.pid or (row[2] == self.pid and row[2])}  # same group or session
        if self.containment == "subreaper":  # orphans of the tree were re-parented to us
            roots |= {p for p in kids.get(self._me, []) if p not in self._pre}
        seen: set[int] = set()
        todo = [p for p in roots if p in table]
        while todo:
            p = todo.pop()
            if p in seen or p == self._me:
                continue
            seen.add(p)
            todo.extend(kids.get(p, []))
        live, gone = {}, set()
        for p in seen:
            if table[p][3] in ("Z", "X"):
                gone.add(p)
                self._reap(p)
            else:
                live[p] = table[p][4]
        return live, gone

    def _group(self) -> dict[int, str]:
        """What can be said without a process table (`ps` is missing or not permitted, as in some sandboxes): the launched process, and
        after it has exited its process group, as the negative number that os.kill takes for a group."""
        if self.proc is not None and self.proc.poll() is None:
            return {self.pid: ""}
        try:
            os.killpg(self.pid, 0)
        except OSError:
            return {}
        return {-self.pid: "process group"}

    def _reap(self, pid: int) -> None:
        """Collect an adopted orphan that has exited, so it does not stay a zombie. Never touches the launched process."""
        if pid == self.pid:
            return
        try:
            os.waitpid(pid, os.WNOHANG)
        except (ChildProcessError, OSError):
            pass

    def survivors(self) -> list[dict]:
        """Processes of the tree that are still running, other than the launched process itself."""
        return [{"pid": p, "name": n} for p, n in sorted(self._live().items()) if p != self.pid]

    # ------------------------------------------------------------------ stop
    def kill(self) -> list[dict]:
        """Stop the launched process and every descendant. Returns the descendants that were stopped."""
        if WINDOWS:
            extra = self.survivors()
            if self._job:
                _win_terminate(self._job)
            elif self.proc is not None and self.proc.poll() is None:
                taskkill(self.pid)
            if self.proc is not None and self.proc.poll() is None:
                try:
                    self.proc.kill()
                except OSError:
                    pass
            return extra
        frozen: dict[int, str] = {}
        for _ in range(40):  # freeze first, so nothing forks while it is being killed
            new = {p: n for p, n in self._live().items() if p not in frozen}
            if not new:
                break
            for p in new:
                try:
                    os.kill(p, signal.SIGSTOP)
                except OSError:
                    pass
            frozen.update(new)
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except OSError:
            pass
        for p in frozen:
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
        end = time.monotonic() + 3
        while time.monotonic() < end:
            rest = {p for p in self._live() if p != self.pid}
            if not rest:
                break
            for p in rest:
                try:
                    os.kill(p, signal.SIGKILL)
                except OSError:
                    pass
            time.sleep(0.05)
        return [{"pid": p, "name": n} for p, n in sorted(frozen.items()) if p != self.pid]

    def close(self) -> None:
        if WINDOWS and self._job:
            _win_close(self._job)
            self._job = None


# ---------------------------------------------------------------------- Windows Job Objects
def _k32():
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = wintypes.HANDLE, [ctypes.c_void_p, wintypes.LPCWSTR]
    k.AssignProcessToJobObject.restype, k.AssignProcessToJobObject.argtypes = wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE]
    k.TerminateJobObject.restype, k.TerminateJobObject.argtypes = wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]
    k.QueryInformationJobObject.restype = wintypes.BOOL
    k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    k.CloseHandle.restype, k.CloseHandle.argtypes = wintypes.BOOL, [wintypes.HANDLE]
    k.OpenProcess.restype, k.OpenProcess.argtypes = wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    return k


def _win_create_job():
    try:
        return _k32().CreateJobObjectW(None, None) or None
    except Exception:
        return None


def _win_assign(job, proc) -> bool:
    try:
        return bool(_k32().AssignProcessToJobObject(job, int(proc._handle)))
    except Exception:
        return False


def _win_resume(proc) -> bool:
    try:
        import ctypes
        from ctypes import wintypes
        nt = ctypes.WinDLL("ntdll")
        nt.NtResumeProcess.restype, nt.NtResumeProcess.argtypes = ctypes.c_long, [wintypes.HANDLE]
        return nt.NtResumeProcess(int(proc._handle)) >= 0
    except Exception:
        return False


def _win_job_pids(job) -> list[int]:
    import ctypes
    from ctypes import wintypes
    n = 4096

    class _List(ctypes.Structure):
        _fields_ = [("assigned", wintypes.DWORD), ("in_list", wintypes.DWORD), ("pids", ctypes.c_size_t * n)]

    buf = _List()
    if not _k32().QueryInformationJobObject(job, 3, ctypes.byref(buf), ctypes.sizeof(buf), None):  # JobObjectBasicProcessIdList
        return []
    return [int(buf.pids[i]) for i in range(min(buf.in_list, n))]


def _win_name(pid: int) -> str:
    import ctypes
    from ctypes import wintypes
    k = _k32()
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return os.path.basename(buf.value) if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        k.CloseHandle(h)


def _win_terminate(job, wait: float = 5.0) -> None:
    """Stop everything in the job and wait (up to `wait` seconds) until it has ended. TerminateJobObject returns earlier,
    while the processes still hold their files and working folder."""
    import ctypes
    handles = []
    try:
        k = _k32()
        k.WaitForSingleObject.restype, k.WaitForSingleObject.argtypes = ctypes.c_uint32, [ctypes.c_void_p, ctypes.c_uint32]
        handles = [h for h in (k.OpenProcess(0x00100000, False, p) for p in _win_job_pids(job)) if h]  # SYNCHRONIZE
    except Exception:
        pass   # then stop without waiting
    try:
        _k32().TerminateJobObject(job, 1)
    except Exception:
        pass
    end = time.monotonic() + wait
    for h in handles:
        k.WaitForSingleObject(h, max(0, int((end - time.monotonic()) * 1000)))
        k.CloseHandle(h)


def _win_close(job) -> None:
    try:
        _k32().CloseHandle(job)
    except Exception:
        pass
