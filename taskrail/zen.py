"""Optional, zero-configuration Zen integration (TaskRail side). Stdlib only; Zen is never required, installed or downloaded.

When a compatible, trusted `zen` executable (zen-agent >= 0.2.0rc2, < 1.0) is on PATH, TaskRail asks it for a hardware
forecast before starting a LOCAL worker (`taskrail run`, `taskrail queue dispatch`, the router's local CLI lanes) and
records the answer in the run receipt. That is ADVISORY by default: nothing is blocked, waited for or reserved.

Modes (environment variable TASKRAIL_ZEN):
  unset / auto   advisory diagnostics when a compatible Zen is found; nothing otherwise (standalone behaviour)
  off            never look for or run Zen (explicit opt-out)
  enforce        opt-in: a local dispatch runs only through `zen queue` (Zen waits for headroom and reserves it), and only
                 with a valid economic authorization (a task token budget with tokens left). Anything missing, invalid or
                 incompatible DEFERS the dispatch (exit 75); it is never run without the check.
TASKRAIL_ZEN_PATH names the executable explicitly (absolute path; the same trust checks apply).
TASKRAIL_ZEN_MIB / TASKRAIL_ZEN_CORES / TASKRAIL_ZEN_WAIT set the per-worker estimate (default 1024 MiB, 1 core) and the
enforce-mode wait (default 60 s).

Security: the executable is resolved from absolute PATH entries only, never from the current directory or the workspace;
on Windows only a .exe is accepted (a .cmd/.bat shim would run through cmd.exe); on POSIX a world-writable file or
directory is refused. Its version and its JSON (schema_version 1) are validated; every call is bounded in time (5 s) and
output (1 MiB). Zen never terminates, suspends or reprioritises other work on TaskRail's behalf, and TaskRail makes no
atomic cross-project reservation claim: Zen's queue reserves on one host for one user only.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

SCHEMA = 1
MIN_VERSION = (0, 2, 0, 2)  # 0.2.0rc2
PROBE_TIMEOUT_S = 5.0
MAX_OUTPUT = 1 << 20
DISCOVERY_TTL_S = 24 * 3600
CHECK_TTL_S = 15.0
EXIT_DEFER = 75


def mode() -> str:
    m = (os.environ.get("TASKRAIL_ZEN") or "auto").strip().lower()
    return m if m in ("off", "auto", "enforce") else "auto"


def _home() -> pathlib.Path:
    return pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail")


def parse_version(text: str):
    """'0.2.0rc2' -> (0, 2, 0, 2); a final release sorts after every rc; None when unparseable."""
    m = re.search(r"(\d+)\.(\d+)\.(\d+)(?:rc(\d+))?(\.dev\d+)?", text or "")
    if not m:
        return None
    rc = int(m.group(4)) if m.group(4) is not None else 999
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), rc - (0.5 if m.group(5) else 0))


def compatible(version) -> bool:
    return version is not None and MIN_VERSION <= version and version[0] < 1


def _inside(p: pathlib.Path, root: pathlib.Path | None) -> bool:
    if root is None:
        return False
    try:
        p.relative_to(root)
        return True
    except ValueError:
        return False


PROJECT_MARKERS = (".git", ".taskrail", "pyproject.toml", "package.json", "setup.py", "Cargo.toml", "go.mod")


def trusted(path, workspace=None) -> tuple[bool, str]:
    """Is this a file TaskRail may execute as Zen? (ok, reason)"""
    p = pathlib.Path(path)
    if not p.is_absolute():
        return False, "not an absolute path"
    try:
        p = p.resolve(strict=True)
    except OSError:
        return False, "does not exist"
    if not p.is_file():
        return False, "not a file"
    if workspace and _inside(p, pathlib.Path(workspace).resolve()):
        return False, "inside the workspace (an untrusted location)"
    cwd = pathlib.Path.cwd().resolve()
    # The current directory is untrusted when it is a project (or the file sits directly in it). Being merely *under* the
    # current directory is not enough to refuse: run from $HOME or /, every install would be "inside" it.
    if p.parent == cwd or (_inside(p, cwd) and any((cwd / m).exists() for m in PROJECT_MARKERS)):
        return False, "inside the current directory (an untrusted location)"
    if os.name == "nt":
        if p.suffix.lower() != ".exe":
            return False, "on Windows only a .exe is accepted"
    else:
        import stat
        st, dst = p.stat(), p.parent.stat()
        if st.st_mode & stat.S_IWOTH:
            return False, "world-writable executable"
        if dst.st_mode & stat.S_IWOTH and not dst.st_mode & stat.S_ISVTX:
            return False, "in a world-writable directory"
        if st.st_uid not in (0, os.getuid()):
            return False, "owned by another user"
        if not os.access(p, os.X_OK):
            return False, "not executable"
    return True, "ok"


def _candidates():
    explicit = os.environ.get("TASKRAIL_ZEN_PATH")
    if explicit:
        yield explicit
        return
    names = ("zen.exe",) if os.name == "nt" else ("zen",)
    seen = set()
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not os.path.isabs(d) or d in seen:  # relative PATH entries (".", "bin") are never searched
            continue
        seen.add(d)
        for n in names:
            c = os.path.join(d, n)
            if os.path.isfile(c):
                yield c


def _bounded(argv, timeout=PROBE_TIMEOUT_S):
    """Run argv with a time bound and an output cap. (returncode, stdout_text, elapsed_ms); stdout None when over the cap."""
    from .shell import group_kwargs, kill_tree
    t0 = time.perf_counter()
    with tempfile.TemporaryFile() as out:
        from . import boundary  # a probe of the local Zen install: TaskRail-initiated, no signing credential
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                                env=boundary.child_env("check"), **group_kwargs())
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            raise
        size = out.tell()
        out.seek(0)
        data = out.read(MAX_OUTPUT + 1)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    if size > MAX_OUTPUT or len(data) > MAX_OUTPUT:
        return rc, None, ms
    return rc, data.decode("utf-8", "replace"), ms


def _load(name):
    try:
        return json.loads((_home() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(name, data):
    try:
        d = _home()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{name}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        os.replace(tmp, d / name)
    except OSError:
        pass  # a cache that cannot be written only costs a re-probe


def discover(workspace=None) -> dict:
    """{found, path, version, compatible, trusted, reason, cached, ms}. Never raises; never runs anything when TASKRAIL_ZEN=off."""
    if mode() == "off":
        return {"found": False, "compatible": False, "reason": "opted out (TASKRAIL_ZEN=off)"}
    t0 = time.perf_counter()
    rejected = []
    for cand in _candidates():
        ok, why = trusted(cand, workspace)
        if not ok:
            rejected.append(f"{cand}: {why}")
            continue
        p = pathlib.Path(cand).resolve()
        st = p.stat()
        key = {"path": str(p), "size": st.st_size, "mtime_ns": st.st_mtime_ns}
        cache = _load("zen_discovery.json")
        entry = (cache.get("entries") or {}).get(str(p)) or {}
        if {k: entry.get(k) for k in key} == key and time.time() - float(entry.get("checked_at", 0)) < DISCOVERY_TTL_S:
            if entry.get("compatible"):
                return {**entry, "found": True, "trusted": True, "cached": True, "ms": round((time.perf_counter() - t0) * 1000, 1)}
            rejected.append(f"{p}: {entry.get('reason')}")
            continue
        try:
            rc, out, _ = _bounded([str(p), "--version"])
        except (OSError, subprocess.SubprocessError) as ex:
            rec = {**key, "version": None, "compatible": False, "reason": f"version probe failed: {type(ex).__name__}"}
        else:
            ver = parse_version(out or "") if rc == 0 else None
            rec = {**key, "version": (out or "").strip()[:40] if ver else None, "compatible": compatible(ver),
                   "reason": "ok" if compatible(ver) else ("version probe failed (an older Zen without --version?)" if ver is None
                                                           else f"version {(out or '').strip()[:40]} is outside the supported range >=0.2.0rc2,<1.0")}
        rec["checked_at"] = time.time()
        entries = {k: v for k, v in (cache.get("entries") or {}).items() if time.time() - float(v.get("checked_at", 0)) < DISCOVERY_TTL_S}
        entries[str(p)] = rec
        _save("zen_discovery.json", {"entries": dict(list(entries.items())[-8:])})
        if rec["compatible"]:
            return {**rec, "found": True, "trusted": True, "cached": False, "ms": round((time.perf_counter() - t0) * 1000, 1)}
        rejected.append(f"{p}: {rec['reason']}")
    return {"found": bool(rejected), "compatible": False, "reason": "; ".join(rejected) or "no zen executable on PATH",
            "ms": round((time.perf_counter() - t0) * 1000, 1)}


def _valid_check(d, workers, mib, rc) -> str | None:
    if not isinstance(d, dict):
        return "not a JSON object"
    if d.get("schema_version") != SCHEMA:
        return f"schema_version {d.get('schema_version')!r} is not {SCHEMA}"
    if d.get("advisory") is not True:
        return "advisory flag missing"
    fit = d.get("workers_fit")
    if type(fit) is not int or not 0 <= fit <= workers or d.get("requested") != workers:
        return "workers_fit/requested invalid"
    if d.get("decision") not in ("fit", "wait") or (d["decision"] == "fit") != (fit == workers) or rc != (0 if fit == workers else EXIT_DEFER):
        return "decision inconsistent with workers_fit or exit code"
    if type(d.get("estimate_mib")) is not int or d["estimate_mib"] < mib:
        return "estimate_mib invalid"
    return None


def estimate():
    def num(name, default, cast):
        try:
            v = cast(os.environ.get(name, default))
            return v if v > 0 else default
        except ValueError:
            return default
    return num("TASKRAIL_ZEN_MIB", 1024, int), num("TASKRAIL_ZEN_CORES", 1.0, float)


def check(workers=1, mib=None, cores=None, pool_mib=None, workspace=None, use_cache=True) -> dict:
    """Hardware forecast from Zen. Always returns a record; 'available' False whenever anything is missing or invalid."""
    dm, dc = estimate()
    mib, cores = int(mib or dm), float(cores or dc)
    disc = discover(workspace)
    rec = {"schema_version": SCHEMA, "mode": mode(), "discovered": disc.get("found", False), "compatible": disc.get("compatible", False),
           "zen_path": disc.get("path"), "zen_version": disc.get("version"), "discovery_ms": disc.get("ms"), "discovery_cached": disc.get("cached"),
           "invoked": False, "available": False, "requested": workers, "mib": mib, "cores": cores, "host": _host(), "platform": sys.platform}
    if not disc.get("compatible"):
        return {**rec, "reason": disc.get("reason")}
    key = f"{workers}|{mib}|{cores}|{pool_mib}"
    cache = _load("zen_check_cache.json") if use_cache else {}
    hit = cache.get(key)
    if hit and time.time() - float(hit.get("at", 0)) < CHECK_TTL_S and hit.get("zen_path") == disc.get("path"):
        return {**rec, **hit["rec"], "check_cached": True}
    argv = [disc["path"], "check", "--mib", str(mib), "--cores", str(cores), "--workers", str(workers), "--json"]
    if pool_mib:
        argv[-1:-1] = ["--pool-mib", str(int(pool_mib))]  # before --json, after every flag/value pair
    try:
        rc, out, ms = _bounded(argv)
    except subprocess.TimeoutExpired:
        return {**rec, "invoked": True, "reason": f"zen check timed out after {PROBE_TIMEOUT_S:.0f} s"}
    except OSError as ex:
        return {**rec, "invoked": True, "reason": f"zen check could not start: {ex}"}
    rec.update(invoked=True, check_ms=ms)
    if out is None:
        return {**rec, "reason": "zen check output exceeded 1 MiB"}
    try:
        d = json.loads(out)
    except ValueError:
        return {**rec, "reason": "zen check did not return JSON"}
    bad = _valid_check(d, workers, mib, rc)
    if bad:
        return {**rec, "reason": f"invalid zen check response: {bad}"}
    got = {"available": True, "decision": d["decision"], "workers_fit": d["workers_fit"], "estimate_mib": d["estimate_mib"],
           "free_mib": d.get("free_mib"), "free_cores": d.get("free_cores"), "reasons": (d.get("reasons") or [])[:5],
           "warnings": (d.get("warnings") or [])[:5], "check_ms": ms, "reason": "ok"}
    cache[key] = {"at": time.time(), "zen_path": disc.get("path"), "rec": got}
    _save("zen_check_cache.json", {k: v for k, v in cache.items() if time.time() - float(v.get("at", 0)) < CHECK_TTL_S})
    return {**rec, **got, "check_cached": False}


def _host():
    import platform
    return platform.node()


def economic_allowance(task) -> dict:
    """TaskRail's remaining economic authorization for one task, schema 1. Unknown stays null; nothing is invented.
    Tasks carry a TOKEN budget only; money is not task-scoped (router accounts have their own caps), so USD fields are null."""
    ex = (task or {}).get("execution") or {}
    budget = ex.get("budget") or {}
    cap = budget.get("max_tokens")
    used = ex.get("tokens_used")
    running = ex.get("state") == "running"
    now = int(time.time())
    out = {"schema_version": SCHEMA, "task": (task or {}).get("id"), "issued": now, "expires": now + 60, "unit": "tokens",
           "authorized": int(cap) if isinstance(cap, (int, float)) else None,
           "recorded": int(used) if isinstance(used, (int, float)) else (0 if cap is not None else None),
           "reserved": None if running else 0,
           "estimated": None,
           "remaining": None,
           "usd": {"authorized": None, "reserved": None, "estimated": None, "recorded": None, "remaining": None},
           "unknown": []}
    if out["authorized"] is None:
        out["unknown"].append("authorized: the task has no token budget (--max-tokens)")
    if running:
        out["unknown"].append("reserved: a run is in progress and its usage is not recorded yet")
    if out["authorized"] is not None and not running:
        out["remaining"] = max(0, out["authorized"] - (out["recorded"] or 0))
    if ex.get("unreported_runs") or ex.get("partial_runs"):
        out["unknown"].append(f"recorded: a lower bound, {int(ex.get('unreported_runs') or 0) + int(ex.get('partial_runs') or 0)} run(s) did not report all usage")
    from . import money
    if money.cap(ex) is None:
        out["unknown"].append("usd: this task has no dollar limit (--max-usd); router account caps are not task-scoped")
    else:
        known = money.summary(ex)["usd"]
        out["usd"].update(authorized=money.cap(ex) / 1e6, recorded=known, remaining=None if running else money.left(ex) / 1e6)
    return out


def combine(economic_limit, hardware: dict | None, requested: int) -> dict:
    """Recommended worker count = the lowest SUPPORTED limit. Unknown limits are reported, never treated as zero or infinity."""
    limits = {"requested": requested}
    if economic_limit is not None:
        limits["economic"] = int(economic_limit)
    if hardware and hardware.get("available"):
        limits["hardware"] = int(hardware["workers_fit"])
    rec = min(limits.values())
    return {"schema_version": SCHEMA, "requested": requested, "economic_limit": limits.get("economic"), "hardware_limit": limits.get("hardware"),
            "recommended": rec, "limited_by": sorted(k for k, v in limits.items() if v == rec and k != "requested") or ["requested"],
            "unknown": [k for k in ("economic", "hardware") if k not in limits]}


def queue_argv(zen_path, run_id, worker_argv, mib, cores, wait_s):
    """Enforce mode: run the worker under `zen queue` (wait for headroom, reserve, run in the foreground)."""
    return [zen_path, "queue", "--mib", str(mib), "--cores", str(cores), "--wait", str(wait_s), "--class", run_id, "--", *worker_argv]


def receipt_for(zen_path, run_id) -> dict | None:
    """Zen's queue receipt for this run (matched by class == run id), or None. Bounded like every other call."""
    try:
        rc, out, _ = _bounded([zen_path, "stats", "--json"])
        rows = json.loads(out) if rc == 0 and out else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    rows = [r for r in rows if isinstance(r, dict) and r.get("schema_version") == SCHEMA and r.get("workload") == run_id]
    if len(rows) != 1:
        return None
    r = rows[0]
    keep = ("status", "exit_code", "wait_s", "elapsed_s", "cpu_s", "peak_bytes", "mean_rss_bytes", "enforced")
    return {k: r.get(k) for k in keep}


def wait_s():
    try:
        return max(0.0, float(os.environ.get("TASKRAIL_ZEN_WAIT", 60)))
    except ValueError:
        return 60.0
