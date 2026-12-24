"""Who is writing which files of a project right now, and whose work a changed file is.

The first running task works in the project itself. A task that starts while another one runs gets a private copy (projectcopy.py) and hands
in only its declared files, if nobody changed them meanwhile. Where a copy is not possible, or the write sets overlap or are not declared, the
second task is refused: the tasks take turns. So at most one worker at a time has the project as its folder, and a file of another task that
changes there was changed by that worker: it gets no pass, and the other task is shown as changed, never as verified. Edits a person makes
while no worker runs are not reported.

A claim names its owner by process id and start time, so a crashed owner does not block, nor does a process that got its number later. This is
bookkeeping between honest workers, not a sandbox: a worker in a copy can still reach the project by its full path. Everything here lives in
`.taskrail/writers/`, changed only under one file lock that the system frees after a crash."""
from __future__ import annotations

import contextlib, os, platform, sys, threading, time
from pathlib import Path
from typing import Any

from . import ledgerio, proctree, projectcopy, verify

CHAIN = "TASKRAIL_WRITER_RUNS"  # the runs this process works for: a worker that uses TaskRail itself does not conflict with its own run


@contextlib.contextmanager
def _locked(state: Path):
    (state / "writers").mkdir(parents=True, exist_ok=True)
    with ledgerio.file_lock(state / "writers" / "registry", timeout=120) as held:
        if not held:
            raise SystemExit("Another TaskRail command is holding this project's list of running workers; try again.")
        yield


class TaskBusy(SystemExit):
    """Another command runs, proves or decides on this task right now."""


_HELD: set[tuple[str, int]] = set()


@contextlib.contextmanager
def _reentrant(path: Path, wait: float, busy: SystemExit):
    """A cross-process lock that the same thread may take again. The system frees it when its process ends."""
    key = (os.path.abspath(path), threading.get_ident())
    if key in _HELD:
        yield
        return
    with ledgerio.file_lock(path, timeout=wait) as held:
        if not held:
            raise busy
        _HELD.add(key)
        try:
            yield
        finally:
            _HELD.discard(key)


def task_lock(state: Path, task_id: str, wait: float = 2.0):
    """Held by whoever reads a task, works on it and stores it again: a run from start to end, a proof, a decision."""
    return _reentrant(state / "writers" / "tasks" / verify.check_task_id(task_id), wait, TaskBusy(
        f"Refused: task {task_id} is already running or being checked by another command. Nothing was changed; wait until that ends."))


def active_lock(state: Path):
    """Held for a moment while the active task is selected or its copies at the top of the state folder are written. Never wait for another lock inside."""
    return _reentrant(state / "writers" / "active", 60, SystemExit("Another TaskRail command is changing the active task of this project; try again."))


def _rows(folder: Path) -> list[tuple[Path, dict[str, Any]]]:
    rows = [(p, verify._read(p)) for p in sorted(folder.glob("*.json"))]
    return [(p, r) for p, r in rows if isinstance(r, dict) and isinstance(r.get("task"), str)]


def _record(state: Path, task_id: str) -> Path:
    return state / "writers" / "outputs" / f"{verify.check_task_id(task_id)}.json"


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    verify._atomic_write(path, data)


def _declared(state: Path, task_id: str) -> list[str]:
    return [str(d) for d in (verify.latest_contract(state, task_id) or {}).get("deliverables") or []]


def _paths(root: Path, deliverables: list[str]) -> list[str]:
    """Real paths, compared without case: on Windows and macOS `A.txt` and `a.txt` are one file."""
    base = root.resolve()
    return sorted({str((base / d).resolve()).casefold() for d in deliverables})


def _shared(a: list[str], b: list[str]) -> list[str]:
    def inside(x: str, y: str) -> bool:
        return x == y or x.startswith(y.rstrip(os.sep) + os.sep)
    return sorted({x if inside(x, y) else y for x in a for y in b if inside(x, y) or inside(y, x)})


def _process_alive(pid: Any, started: Any) -> bool:
    try:
        return not proctree.gone(int(pid), started)  # what cannot be established counts as alive
    except (TypeError, ValueError, OverflowError):
        return False


def _live(claim: dict[str, Any]) -> bool:
    if claim.get("host") != platform.node():
        return True  # started on another machine: cannot be told from here
    if _process_alive(claim.get("pid"), claim.get("started")):
        return True
    if claim.get("copy"):
        return False
    # The runner was killed outright. Its worker may still be writing, but only counts until its time limit.
    until = claim.get("until")
    return bool(claim.get("worker")) and isinstance(until, (int, float)) and time.time() < until and _process_alive(claim["worker"], claim.get("worker_started"))


def _digests(root: Path, state: Path, task_id: str, cache: dict[Any, Any]) -> dict[str, Any]:
    want = _declared(state, task_id)
    if tuple(want) not in cache:
        cache[tuple(want)] = verify.bound_artifacts(root, {"deliverables": want})[0]
    return cache[tuple(want)]


def _add_note(state: Path, run: str, files: list[str]) -> None:
    """The worker of `run` changed files that other tasks delivered or are working on, outside what its task declared."""
    path = state / "writers" / "notes" / f"{run}.json"
    old = (verify._read(path) or {}).get("files") or []
    _write(path, {"files": sorted({*old, *files})})


def _foreign(root: Path, writes: list[str], files: Any) -> list[str]:
    """Those of `files` that lie outside a declared write set. A task that declared nothing may write anywhere."""
    return [f for f in files if writes and f != verify.WORKSPACE_KEY and not _shared(writes, _paths(root, [f]))]


def _settle(root: Path, state: Path, claim: dict[str, Any], live: list[dict[str, Any]]) -> None:
    """The run of `claim` is over: note every other task whose files in the project are no longer what they were, and who did it."""
    live = [c for c in live if c.get("run") != claim.get("run") and not c.get("delivered")]  # one that has delivered is finished
    writers = [claim, *(c for c in live if _writes_here(c))]
    cache: dict[Any, Any] = {}
    if claim.get("copy"):  # it changed nothing in the project but what it delivered, just now and under this lock
        brought = _paths(root, claim["delivery"]["items"]) if claim.get("delivered") else []
        for path, rec in _rows(state / "writers" / "outputs") if brought else []:
            now, old = _digests(root, state, rec["task"], cache), rec.get("files") or {}
            files = [k for k in now if now[k] != old.get(k) and k != verify.WORKSPACE_KEY and _shared(brought, _paths(root, [k]))]
            if files and rec["task"] != claim["task"]:
                rec.setdefault("changed_by", []).append({"task": claim["task"], "run": claim["run"], "files": files})
                rec["files"] = {**old, **{k: now[k] for k in files}}
                _write(path, rec)
        return
    for path, rec in _rows(state / "writers" / "outputs"):
        if rec["task"] == claim["task"] or any(c["task"] == rec["task"] for c in live):
            continue
        now, old = _digests(root, state, rec["task"], cache), rec.get("files") or {}
        files = sorted(k for k in {*now, *old} if now.get(k) != old.get(k))
        if not files:
            continue
        for c in writers:
            out = _foreign(root, c.get("writes") or [], files)
            if out:
                _add_note(state, c["run"], out)
        rec.setdefault("changed_by", []).append({"task": claim["task"], "run": claim.get("run"), "files": files})
        rec["files"] = now
        _write(path, rec)
    for c in live:
        _target_changed(root, state, c, writers)


def _target_changed(root: Path, state: Path, c: dict[str, Any], writers: list[dict[str, Any]]) -> None:
    """A task works on a copy, and its files changed in the project: its delivery will be refused. Note once who did it."""
    seen = state / "writers" / "notes" / f"{c.get('run')}.hit.json"
    if not c.get("copy") or (c.get("delivery") or {}).get("left") or seen.exists():
        return
    base = c.get("base") or {}
    files = [d for d, h in projectcopy.digests(root, list(base)).items() if h != base[d]]
    for w in writers if files else []:
        if w.get("run") != c.get("run") and _foreign(root, w.get("writes") or [], files):
            _add_note(state, w["run"], files)
            _write(seen, {})


def _end_orphan(claim: dict[str, Any]) -> None:
    """The runner of a copy was killed: what its worker still does can never be delivered, so the worker is stopped too."""
    pid = claim.get("worker")
    if claim.get("host") != platform.node() or not pid or not _process_alive(pid, claim.get("worker_started")):
        return
    if os.name == "nt":
        import subprocess
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=20, creationflags=0x08000000)
    else:
        import signal
        with contextlib.suppress(OSError):
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGKILL)


def _forget(state: Path, run: str) -> None:
    for name in (f"{run}.json", f"{run}.hit.json"):
        (state / "writers" / "notes" / name).unlink(missing_ok=True)


def _finish(root: Path, state: Path, claim: dict[str, Any], live: list[dict[str, Any]], record: bool, **extra: Any) -> None:
    """Settle an ended run and store what its task's files are now."""
    _settle(root, state, claim, live)
    outside = (verify._read(state / "writers" / "notes" / f"{claim['run']}.json") or {}).get("files")
    if record or outside:
        _write(_record(state, claim["task"]), {"task": claim["task"], "run": claim["run"], "files": _digests(root, state, claim["task"], {}),
                                               **({"outside": outside} if outside else {}), **extra})
    _forget(state, claim["run"])


def _sweep(root: Path, state: Path) -> list[dict[str, Any]]:
    """Claims of runs that are still going on. Those of crashed runs are settled and removed, with everything they left."""
    live, dead = [], []
    for path, claim in _rows(state / "writers" / "claims"):
        (live if _live(claim) else dead).append((path, claim))
    going = [c for _, c in live]
    for path, claim in dead:
        if claim.get("proof"):
            path.unlink(missing_ok=True)
            continue
        if claim.get("copy"):
            _end_orphan(claim)
            if claim.get("delivery") and not claim.get("delivered"):
                claim["delivery"]["left"] = projectcopy.undo(root, projectcopy.folder(state, claim["run"]), claim["delivery"])
                if claim["delivery"]["left"]:  # the claim stays as the journal: tried again at every sweep, and its files stay reserved
                    _write(path, claim)
                    going.append(claim)
                    continue
        unrecorded = bool(claim.get("delivered")) and (verify._read(_record(state, claim["task"])) or {}).get("run") != claim["run"]
        _finish(root, state, claim, going, record=unrecorded)
        path.unlink(missing_ok=True)
    copies = state / "copies"
    if copies.is_dir():
        for place in list(copies.iterdir()):
            if not any(c.get("run") == place.name for c in going):
                projectcopy.remove(place)
    return going


def clean(root: Path, state: Path) -> None:
    """Remove what killed runs left behind."""
    if (state / "writers" / "claims").is_dir() or (state / "copies").is_dir():
        with _locked(state):
            _sweep(root, state)


def _writes_here(c: dict[str, Any]) -> bool:
    """Its worker has the project itself as its folder."""
    return not c.get("copy") and not c.get("proof")


def _doing(c: dict[str, Any]) -> str:
    if (c.get("delivery") or {}).get("left"):
        return f"a delivery of task {c['task']} is not taken back completely"
    return f"task {c['task']} is " + ("being checked" if c.get("proof") else "running") + " in this project"


def _others(claims: list[dict[str, Any]], task_id: str) -> list[dict[str, Any]]:
    mine = (os.environ.get(CHAIN) or "").split(",")
    return [c for c in claims if c["task"] != task_id and c.get("run") not in mine]


def _name(path: str, root: Path) -> str:
    base = str(root.resolve()).casefold()
    return path[len(base):].lstrip("\\/").replace("\\", "/") or "." if path.startswith(base) else path


def _conflict(root: Path, state: Path, task_id: str, claims: list[dict[str, Any]], proof: bool = False) -> str | None:
    want = _paths(root, _declared(state, task_id))
    for c in claims:
        plan = c.get("delivery") or {}
        if plan.get("left") and (not want or _shared(want, _paths(root, plan["items"]))):
            return f"Refused: {projectcopy.kept(projectcopy.folder(state, c['run']), plan)}. Nothing was started."
    if proof:  # two proofs do not disturb each other, nor does a check that is part of the task's own run
        claims = [c for c in _others(claims, task_id) if not c.get("proof")]
    for c in claims:
        if c["task"] == task_id:
            if c.get("host") != platform.node():
                return (f"Refused: task {task_id} is running on {c.get('host')}. Nothing was started. Wait for it; if that machine is gone, delete "
                        f"{state / 'writers' / 'claims' / (str(c.get('run')) + '.json')}")
            if _process_alive(c.get("pid"), c.get("started")):
                return f"task {task_id} is already running (runner pid {c.get('pid')}); wait for it or stop it first"
            return (f"Refused: the runner of an earlier run of task {task_id} was killed, but its worker (pid {c.get('worker')}) is still running and may "
                    "write the same files. Nothing was started. Stop that worker or wait until it ends, then run the task again.")
    for c in _others(claims, task_id):
        have = [str(x) for x in c.get("writes") or []]
        both = _shared(want, have)
        if want and have and not both:
            continue
        why = (f"both write {', '.join(_name(x, root) for x in both[:5])}" if both else
               " and ".join(t for t, d in (("this task", want), (f"task {c['task']}", have)) if not d) + " declared no --deliverable, so any file may be written by both")
        who = f"runner pid {c.get('pid')} on {c.get('host')}" if c.get("host") != platform.node() or _process_alive(c.get("pid"), c.get("started")) else \
              f"its runner is gone, but its worker pid {c.get('worker')} is still running"
        return (f"Refused: {_doing(c)} ({who}) and {why}. Nothing was started. Wait until it ends, declare separate "
                "outputs for both tasks (`taskrail new ... --deliverable PATH`), or give each task its own checkout (`git worktree add`).")
    return None


def _turns(others: list[dict[str, Any]], why: Any) -> str:
    return (f"Refused: {_doing(others[0])}, and this task cannot work on a private copy meanwhile: {why}. "
            "Nothing was started. Wait until that task ends and run this one later.")


def refusal(root: Path, state: Path, task_id: str, adapter: str | None = None, command: str | None = None) -> str | None:
    """Why a run of this task would be refused now, or None."""
    if not (state / "writers" / "claims").is_dir():
        return None
    with _locked(state):
        claims = _sweep(root, state)
        others = _others(claims, task_id)
        why = _conflict(root, state, task_id, claims)
        if not why and others:
            try:
                projectcopy.check(root, _declared(state, task_id), adapter, command)
            except projectcopy.NoCopy as exc:
                why = _turns(others, exc)
        return why


class Claim:
    def __init__(self, root: Path, state: Path, row: dict[str, Any]):
        self.root, self.state, self.row, self.ran = root, state, row, False
        self.path = state / "writers" / "claims" / f"{row['run']}.json"
        self.env = {CHAIN: ",".join(x for x in ((os.environ.get(CHAIN) or ""), row["run"]) if x)}
        self.wrote = False
        self.cwd, self.before, self.conflict, self.undelivered, self.discarded, self.saved = root, {}, None, None, [], False

    def worker(self, pid: int) -> None:
        self.ran = True
        self.row.update(worker=pid, worker_started=proctree.started(pid))
        _write(self.path, self.row)

    def never_ran(self) -> None:
        """What was started was only the wait for its turn."""
        self.ran = False

    def _plan(self, plan: dict[str, Any]) -> None:
        self.row["delivery"] = plan
        _write(self.path, self.row)

    def _why_nothing(self) -> str | None:
        """Reasons in the copy itself: a declared result is missing, or this worker changed none and there is no earlier result of its own."""
        new, base = projectcopy.digests(self.cwd, list(self.row["base"])), self.row["base"]
        missing = [d for d in new if new[d] is None]
        if missing:
            return f"the worker left no usable {', '.join(missing[:5])}, which the task declares"
        rec = verify._read(_record(self.state, self.row["task"])) or {}
        own = rec.get("run") and not (rec.get("changed_by") or rec.get("conflict") or rec.get("outside"))
        if new == base and not self.wrote and not (own and rec.get("files") == _digests(self.root, self.state, self.row["task"], {})):
            return "the worker changed none of the declared files, so there is no result of this run"
        return None

    def deliver(self, failed: str | None = None) -> None:
        """The worker has ended. From a private copy: bring the declared files into the project, or say why not. In the project: nothing to do."""
        if not self.row.get("copy"):
            return
        place = projectcopy.folder(self.state, self.row["run"])
        with _locked(self.state):
            self.discarded = projectcopy.discarded(self.cwd, self.before, list(self.row["base"]))
            self.wrote = projectcopy.rewritten(self.cwd, self.before, list(self.row["base"]))
            why = failed or self._why_nothing()
            conflict = not why
            ok, why = (False, why) if why else projectcopy.deliver(self.root, place, self.row["base"], self._plan)
            if ok and not self.wrote:
                self.saved = True  # nothing changed: the earlier result of this task stays what it is
                return
            self.row["delivered"] = ok
            _write(self.path, self.row)  # from here on the delivery counts, also after a kill
            self.undelivered = None if ok else why + (". Nothing was delivered" if not (self.row.get("delivery") or {}).get("left") else "") + "; run the task again"
            self.conflict = self.undelivered if conflict else None
            live = [c for c in _sweep(self.root, self.state) if c.get("run") != self.row["run"]]
            if not ok:
                _target_changed(self.root, self.state, self.row, [c for c in live if _writes_here(c)])
            _finish(self.root, self.state, self.row, live, record=True, **({"copied": True} if ok else {"conflict": self.undelivered}))
            self.saved = True


def _not_ours(root: Path, state: Path, declared: list[str], found: dict[str, tuple], shared: list[dict[str, Any]]) -> None:
    """A declared output that changed after the worker in the project started may be that worker's: this task must not build on it or be credited
    with it. What a run delivered from a copy meanwhile is known."""
    since = min((float(c.get("since") or 0) for c in shared), default=None)
    late = projectcopy.changed_since(root, declared, found, since) if since is not None else []
    if late:
        now = projectcopy.digests(root, declared)
        known = [r.get("files") or {} for _, r in _rows(state / "writers" / "outputs") if r.get("copied") and not r.get("changed_by")]
        late = [d for d in late if not any(now.get(d) is not None and f.get(d) == now[d] for f in known)]
    if late:
        raise projectcopy.NoCopy(f"{', '.join(late[:5])} changed after that task started, so it may be that task's work")


@contextlib.contextmanager
def claim(root: Path, state: Path, task_id: str, run_id: str, limit_s: float, adapter: str | None = None, command: str | None = None, bundle: Path | None = None):
    """Hold the task's write set while its worker runs, in the project or in a private copy (`cwd`), or SystemExit when neither is safe now."""
    from .shell import _sigterm_unwinds
    with contextlib.ExitStack() as stack:
        with _locked(state):
            claims = _sweep(root, state)
            why = _conflict(root, state, task_id, claims)
            if why:
                raise SystemExit(why)
            others = _others(claims, task_id)
            if not claims:  # nobody was writing: what differs since the last run was changed by a person, not by a worker
                cache: dict[Any, Any] = {}
                for path, rec in _rows(state / "writers" / "outputs"):
                    now = rec.get("files") if rec["task"] == task_id else _digests(root, state, rec["task"], cache)
                    if now != rec.get("files"):
                        rec["files"] = now
                        _write(path, rec)
            declared = _declared(state, task_id)
            held = Claim(root, state, {"task": task_id, "run": run_id, "pid": os.getpid(), "started": proctree.started(os.getpid()), "host": platform.node(),
                                       "since": time.time(), "until": time.time() + limit_s, "writes": _paths(root, declared)})
            if others:
                stack.enter_context(_sigterm_unwinds())  # a stop during the copying must not leave it behind
                place = projectcopy.folder(state, run_id)
                try:
                    found = projectcopy.check(root, declared, adapter, command)
                    _not_ours(root, state, declared, found, [c for c in others if _writes_here(c)])
                    held.before = projectcopy.make(root, place, found, bundle or place / "none")
                    held.cwd = place / "project"
                    held.row.update(copy=True, base=projectcopy.digests(held.cwd, declared))
                    held.env.update(TASKRAIL_PROJECT_COPY=str(held.cwd), PWD=str(held.cwd))
                    _write(held.path, held.row)
                except projectcopy.NoCopy as exc:
                    projectcopy.remove(place)
                    raise SystemExit(_turns(others, exc))
                except BaseException:
                    projectcopy.remove(place)
                    raise
                print(f"note: {_doing(others[0])}, so this task works on a private copy. Only its declared files come back: "
                      + ", ".join(declared[:5]), file=sys.stderr)
            else:
                _write(held.path, held.row)
        try:
            yield held
        finally:
            with _locked(state):
                if held.ran and not held.saved and not held.row.get("copy"):
                    _finish(root, state, held.row, _sweep(root, state), record=True)
                plan = held.row.get("delivery")
                if plan and not held.row.get("delivered"):  # stopped in the middle of it, or taken back only in part
                    plan["left"] = projectcopy.undo(root, projectcopy.folder(state, run_id), plan)
                    if plan["left"]:
                        _write(held.path, held.row)
                        print(f"warning: {projectcopy.kept(projectcopy.folder(state, run_id), plan)}.", file=sys.stderr)
                if held.row.get("copy") and held.ran and not held.saved:
                    print("note: this run was stopped while it worked on a private copy; nothing was delivered.", file=sys.stderr)
                _forget(state, run_id)
                if not (plan or {}).get("left"):
                    held.path.unlink(missing_ok=True)
                    if held.row.get("copy") and not projectcopy.remove(projectcopy.folder(state, run_id)):
                        print("note: the private copy is still in use by a program; the next TaskRail command removes it.", file=sys.stderr)


@contextlib.contextmanager
def checking(root: Path, state: Path, task_id: str):
    """Hold the task's files from before its checks until the result is recorded: a worker that may write them could show the checks other
    contents than those that are recorded. Refused while such a worker runs; one that starts meanwhile is refused or gets a private copy."""
    run_id = f"proof-{time.time_ns()}"
    path, before = state / "writers" / "claims" / f"{run_id}.json", os.environ.get(CHAIN)
    with _locked(state):
        why = _conflict(root, state, task_id, _sweep(root, state), proof=True)
        if why:
            raise SystemExit(why)
        _write(path, {"task": task_id, "run": run_id, "pid": os.getpid(), "started": proctree.started(os.getpid()), "host": platform.node(),
                      "until": 0, "writes": _paths(root, _declared(state, task_id)), "proof": True})
    os.environ[CHAIN] = ",".join(x for x in (before, run_id) if x)  # a check that uses TaskRail itself is part of this proof
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(CHAIN, None)
        else:
            os.environ[CHAIN] = before
        with _locked(state):
            path.unlink(missing_ok=True)


def before_checks(root: Path, state: Path, task_id: str) -> str | None:
    """Call before a task's checks run: from here on, a change to its files by a worker is noticed. Returns the run whose result is checked."""
    with _locked(state):
        claims, path = _sweep(root, state), _record(state, task_id)
        rec = verify._read(path)
        if not rec or any(c["task"] == task_id and _writes_here(c) for c in claims):
            rec = {"task": task_id, "run": None, "files": _digests(root, state, task_id, {})}
            _write(path, rec)
        elif rec.get("changed_by"):
            now, files, good = _digests(root, state, task_id, {}), rec.get("files") or {}, rec.get("good") or {}
            by_hand = rec.get("run") is None and not any(_writes_here(c) for c in claims)
            # file by file: the verified contents are back, or a person who works without `run` wrote that file again
            healed = {f for x in rec["changed_by"] for f in x["files"] if (f in good and now.get(f) == good[f]) or (by_hand and now.get(f) != files.get(f))}
            left = [{**x, "files": [f for f in x["files"] if f not in healed]} for x in rec["changed_by"]]
            rec["changed_by"] = [x for x in left if x["files"]]
            rec["files"] = {**files, **{f: now.get(f) for f in healed}}
            _write(path, rec)
        return rec.get("run")


def foreign_changes(root: Path, state: Path, task_id: str, mark: str | None = None) -> str | None:
    """After the checks: why the result cannot be credited to this task, or None."""
    with _locked(state):
        claims = _sweep(root, state)
        rec = verify._read(_record(state, task_id)) or {}
        found = [x for x in rec.get("changed_by") or [] if isinstance(x, dict)]
        shared = [c for c in _others(claims, task_id) if _writes_here(c)]
        if shared and rec and _digests(root, state, task_id, {}) != rec.get("files"):
            found.append({"task": shared[0]["task"], "files": []})
        chain = (os.environ.get(CHAIN) or "").split(",")
        again = rec.get("run") != mark or any(c["task"] == task_id and not c.get("proof") and c.get("run") not in chain for c in claims)
        if not found and not _declared(state, task_id) and rec.get("run") is None:
            _record(state, task_id).unlink(missing_ok=True)
        if again:  # the check may have seen a half-finished state
            return "this task's own worker was running during the check; prove it again when the run has ended"
        if rec.get("conflict"):
            return f"the last run of this task delivered nothing: {rec['conflict']}"
        if rec.get("outside"):
            return (f"while this task's worker ran, files that belong to other tasks and that this task did not declare changed ({', '.join(map(str, rec['outside'][:5]))}): "
                    "it gets no pass. Put those files right, then run this task again")
        if not found:
            return None
        what = sorted({"the project" if f == verify.WORKSPACE_KEY else str(f) for x in found for f in x.get("files") or []})
        return (f"files of this task{' (' + ', '.join(what[:5]) + ')' if what else ''} changed while task {', '.join(sorted({str(x.get('task')) for x in found}))} was running, "
                + ("after this task's own run" if rec.get("run") else "not by this task")
                + ": the result cannot be credited to this task. Run it again and prove it before other work changes its files")


def credited(state: Path, task_id: str, checked: dict[str, Any]) -> None:
    """The task is verified. Its declared files stay known by their contents: when another task's worker replaces them later, a new check would
    otherwise credit that work to this task. A task that declared nothing has no files of its own to keep apart."""
    path = _record(state, task_id)
    with _locked(state):
        rec = verify._read(path)
        if rec and _declared(state, task_id):
            rec["good"] = checked  # what the checks saw; the files may have been replaced since
            if not rec.get("changed_by"):
                rec["files"] = checked
            _write(path, rec)
        else:
            path.unlink(missing_ok=True)
