"""Separate workspaces for lane sessions that run at the same time (used by run.py; standard library only).

OpenClaw ties a workspace to an agent, not to a session. So every parallel session gets an agent of its own (a "slot": lnworker, lnworker2,
...), for as long as it runs, also across two runs started at once. With one worker agent, sessions take turns. Before each session its slot
is emptied and filled with the lane's last accepted copy, clean originals and nothing of other lanes. After it, only the lane's own folder is
taken into the run's result, which no worker can reach. Whatever else the session changed is recorded as a violation and thrown away.
"""
import contextlib, filecmp, json, os, re, shutil, stat, sys, tempfile, time

sys.path.insert(0, os.environ.get("TASKRAIL_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
from taskrail import ledgerio, proctree  # noqa: E402

GIVEN = ("BRIEF.md", "accept.py")


def worker_agents(base, state, first):
    """The agents that may run lane sessions: LN_WORKERS (comma separated), else `first` and `first2`, `first3`, ... in the OpenClaw profile."""
    try:
        cfg = json.load(open(f"{state}/openclaw.json", encoding="utf-8"))["agents"]
        rows = [a for a in cfg.get("list") or [] if isinstance(a, dict)]
        rows += [{**a, "id": k} for k, a in (cfg.get("entries") or {}).items() if isinstance(a, dict)]   # OpenClaw 2026.12: a table by id
        listed = {a["id"]: a.get("workspace") for a in rows if isinstance(a.get("id"), str)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        listed = {}
    named = [a.strip() for a in os.environ.get("LN_WORKERS", "").split(",") if a.strip()]
    agents = list(dict.fromkeys(named or sorted((a for a in listed if re.fullmatch(re.escape(first) + r"-?\d*", a)), key=lambda a: (len(a), a)))) or [first]
    for a in agents:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", a):
            raise ValueError(f"not an agent id: {a!r}")
        if listed.get(a) and os.path.realpath(os.path.expanduser(listed[a])) != os.path.realpath(f"{base}/ws/{a}"):
            raise ValueError(f"agent {a} works in {listed[a]}, not in {base}/ws/{a}: two agents must never share a workspace")
    return agents


# ---------------- slots ----------------
def _busy(base, agent, quiet):
    """A session that did not end in good order (its controller was killed) may still be writing in this workspace. It counts while its
    process lives or the agent is not `quiet`, at most until its time limit has passed."""
    p = f"{base}/ws/.session-{agent}.json"
    try:
        s = json.load(open(p, encoding="utf-8"))
        if time.time() < s["until"] and (not proctree.gone(s["pid"], s["started"]) or not quiet(agent)):
            return True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    with contextlib.suppress(OSError):
        os.remove(p)
    return False


def session_started(base, agent, pid, limit_s):
    with open(f"{base}/ws/.session-{agent}.json", "w", encoding="utf-8") as f:
        json.dump({"pid": pid, "started": proctree.started(pid), "until": time.time() + limit_s}, f)


def session_ended(base, agent):
    with contextlib.suppress(OSError):
        os.remove(f"{base}/ws/.session-{agent}.json")


@contextlib.contextmanager
def slot(base, agents, quiet=lambda agent: True, poll_s=1.0, max_wait_s=7200, stop=lambda: False):
    """Hold one agent and its workspace; waits while all are taken. None after max_wait_s or when stop() is true. The system frees the lock
    when its holder dies."""
    os.makedirs(f"{base}/ws", exist_ok=True)
    end = time.time() + max_wait_s
    while True:
        for a in agents:
            with ledgerio.file_lock(f"{base}/ws/.slot-{a}", timeout=0) as held:
                if held and not _busy(base, a, quiet):
                    yield a
                    return
        if stop() or time.time() > end:
            yield None
            return
        time.sleep(poll_s)


@contextlib.contextmanager
def run_lock(base, run_id):
    """One controller per run id."""
    os.makedirs(f"{base}/ws", exist_ok=True)
    with ledgerio.file_lock(f"{base}/ws/.run-{run_id}", timeout=0) as held:
        if not held:
            raise RuntimeError(f"run {run_id} is already going on")
        yield


def other_runs(base, run_id):
    """Ids of other runs that are going on now."""
    out = []
    for n in sorted(os.listdir(f"{base}/ws")):
        if n.startswith(".run-") and n.endswith(".lock") and n != f".run-{run_id}.lock":
            with ledgerio.file_lock(f"{base}/ws/{n[:-5]}", timeout=0) as free:
                if not free:
                    out.append(n[5:-5])
    return out


# ---------------- contents ----------------
def result_dir(base, run_id):
    return f"{base}/out/{run_id}"


def odd_file(top):
    """The first thing below `top` that is neither a plain file nor a plain folder (link, pipe, socket, device), or None. Nothing is opened."""
    if not stat.S_ISDIR(os.lstat(top).st_mode) or is_junction(top):
        return top
    for cur, dirs, files in os.walk(top):
        for n in dirs + files:
            path = os.path.join(cur, n)
            mode = os.lstat(path).st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)) or is_junction(path):
                return path
    return None


def is_junction(path):
    """A Windows folder link, which looks like a plain folder to lstat."""
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT; os.path.isjunction exists only from Python 3.12
    except OSError:
        return False


def fill(ws, fixture, lanes, source=None):
    """Make `ws` hold exactly: the brief, the check, `lanes` (from `source`, else as they were given) and their originals."""
    for lane in lanes:
        for top in {f"{source or fixture}/lanes/{lane}", f"{fixture}/lanes/{lane}"}:
            if odd_file(top):   # copying would follow a link to a file outside the lane
                raise OSError(f"{odd_file(top)} is a link or a special file")
    shutil.rmtree(ws, ignore_errors=True)
    if os.path.lexists(ws):
        raise OSError(f"workspace {ws} could not be emptied")
    os.makedirs(f"{ws}/lanes")
    os.makedirs(f"{ws}/_orig/lanes")
    for f in GIVEN:
        shutil.copy(f"{fixture}/{f}", f"{ws}/{f}")
    for lane in lanes:
        # no compiled files: a model that prints the folder pays for them (22% of the tokens of S6-T1, see RESULTS.md)
        shutil.copytree(f"{source or fixture}/lanes/{lane}", f"{ws}/lanes/{lane}", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(f"{fixture}/lanes/{lane}", f"{ws}/_orig/lanes/{lane}", ignore=shutil.ignore_patterns("__pycache__"))
    return ws


def _same_tree(a, b):
    """Same files with the same contents, no links; __pycache__ does not count."""
    def names(top):
        out = set()
        for cur, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            out |= {os.path.relpath(os.path.join(cur, n), top) for n in files + [d for d in dirs if os.path.islink(os.path.join(cur, d))]}
        return out
    if os.path.islink(a) or not os.path.isdir(a):
        return False
    na = names(a)
    return na == names(b) and all(not os.path.islink(os.path.join(a, n)) and filecmp.cmp(os.path.join(a, n), os.path.join(b, n), shallow=False) for n in na)


def violations(ws, fixture, lanes):
    """What a session changed outside its own lane folders, as paths. Files it adds next to them (notes, agent files) are thrown away unreported."""
    out = [f for f in GIVEN if os.path.islink(f"{ws}/{f}") or not os.path.isfile(f"{ws}/{f}") or not filecmp.cmp(f"{ws}/{f}", f"{fixture}/{f}", shallow=False)]
    out += [f"_orig/lanes/{l}" for l in lanes if not _same_tree(f"{ws}/_orig/lanes/{l}", f"{fixture}/lanes/{l}")]
    here = os.listdir(f"{ws}/lanes") if os.path.isdir(f"{ws}/lanes") and not os.path.islink(f"{ws}/lanes") else []
    return out + [f"lanes/{n}" for n in sorted(here) if n not in lanes]


def collect(ws, result, lane):
    """Take the lane's own folder into the result, all or nothing. Returns why it was not taken, or None. The last accepted copy then stays."""
    src, dst = f"{ws}/lanes/{lane}", f"{result}/lanes/{lane}"
    if os.path.islink(f"{ws}/lanes") or is_junction(f"{ws}/lanes") or os.path.islink(src) or not os.path.isdir(src):
        return f"lanes/{lane} is missing or no longer a folder"
    if odd_file(src):   # a link could lead to another lane or to this machine's own files; reading a pipe never ends
        return f"{os.path.relpath(odd_file(src), ws)} is a link or a special file"
    os.makedirs(f"{result}/tmp", exist_ok=True)
    tmp = tempfile.mkdtemp(dir=f"{result}/tmp")
    try:
        shutil.copytree(src, f"{tmp}/new", ignore=shutil.ignore_patterns("__pycache__"), symlinks=True)
        if os.path.isdir(dst):
            os.replace(dst, f"{tmp}/old")
        try:
            os.replace(f"{tmp}/new", dst)
        except OSError:
            os.replace(f"{tmp}/old", dst)
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return None
