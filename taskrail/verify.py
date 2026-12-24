"""Verification integrity: an acceptance contract frozen before dispatch, and evidence bound to it.

Stdlib only. This module holds the rules; cli.py only calls it.

Vocabulary (kept apart on purpose):
  worker finished     execution.state / process exit        says nothing about correctness
  evidence generated  a proof packet exists                  says nothing about correctness
  verification        verified | failed | inconclusive       decided here, from the frozen contract
  approval            a human decision about a named action  bound to the exact verified state

Trust boundary (see docs/TRUST_BOUNDARY.md): everything under .taskrail/ is writable by whoever can write the
workspace, including the worker. Hashes stored next to the data they protect only detect accident. For
protection against a worker that can write .taskrail/, set TASKRAIL_SEAL_DIR to a directory the worker cannot
write (another OS user, a read-only mount, a separate host) and optionally TASKRAIL_SEAL_KEY (never stored in the
workspace) to sign records. Without those, records are marked trust="local-unsealed".

Three kinds of record carry authority and are signed and sealed the same way: the contract (what success means), the
verification (TaskRail ran the contract), and the approval (a human decided). The signing key never crosses into a
launched process (taskrail/boundary.py), and a gate that holds a key or a seal directory accepts nothing that is not
signed or sealed with it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

SCHEMA = 1
LEVELS = ("L1", "L2", "L3", "L4")
REASON_CHARS = 3000  # how much of the output of a failed check its reason keeps
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")  # \Z, not $: $ also matches before a trailing newline
CONTRACTS_DIR = "contracts"
VERIFICATIONS_DIR = "verifications"
APPROVAL_SCHEMA = 2
WORKSPACE_KEY = "<workspace>"  # artifacts key used when a contract declares no deliverables: the whole workspace is bound
# Never part of the workspace digest: TaskRail's own state, version-control internals, and caches that tools rewrite on
# every run. Anything a task is meant to produce must not live in one of these; declare --deliverable to be explicit.
UNBOUND_DIRS = frozenset({".taskrail", ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
                          ".mypy_cache", ".ruff_cache", ".tox", ".idea", ".vscode"})
BIND_MAX_FILES, BIND_MAX_MB = 10000, 256


_WIN_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def valid_task_id(task_id: Any) -> bool:
    if not (isinstance(task_id, str) and bool(TASK_ID_RE.match(task_id)) and ".." not in task_id):
        return False
    # Windows treats `x.` and `x` as the same file and `con`, `nul`, `com1`... (with any extension) as devices
    return not task_id.endswith(".") and task_id.split(".", 1)[0].upper() not in _WIN_DEVICE_NAMES


def check_task_id(task_id: Any) -> str:
    if not valid_task_id(task_id):
        raise ValueError(f"invalid task id {str(task_id)[:60]!r}: use letters, digits, '.', '_' or '-' (max 128), no '..'")
    return task_id


def canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha(obj: Any) -> str:
    return hashlib.sha256(canon(obj)).hexdigest()


def _patiently(path: Path, action, seconds: float = 1.0):
    """Windows refuses to replace a file that another process is reading at that moment, and to open one being replaced: try again briefly.
    Only for an ordinary, writable file; anything else (a directory, a read-only file) fails at once."""
    end = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if os.name != "nt" or time.monotonic() > end or not path.is_file() or not os.access(path, os.W_OK):
                raise
            time.sleep(0.01)


def _replace(path: Path, fill, in_place: bool = False) -> None:
    """Put a complete new file at `path` in one step: `fill(tmp)` writes it next to it first. Readers see the old content or the new, never
    an empty or half-written file, also when the writer is stopped in between. in_place=True: the file keeps its mode,
    and if another program holds the file so that it cannot be replaced (Windows), it is written directly, as the last resort.
    A link at `path` is replaced, never followed: a planted link must not lead the write to another file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{time.time_ns()}.tmp")
    try:
        fill(tmp)
        if in_place and path.is_file() and not path.is_symlink() and os.name != "nt":
            os.chmod(tmp, path.stat().st_mode & 0o7777)
        try:
            _patiently(path, lambda: os.replace(tmp, path))
        except PermissionError:
            if not in_place or os.name != "nt" or path.is_symlink():
                raise
            fill(path)
    finally:
        if os.path.lexists(tmp):
            os.chmod(tmp, 0o600)  # a copy of a read-only file is read-only, and Windows does not delete those
            tmp.unlink(missing_ok=True)


def _atomic_write(path: Path, data: dict[str, Any], in_place: bool = False) -> None:
    text = json.dumps(data, indent=2, sort_keys=True) + "\n"
    _replace(path, lambda p: p.write_text(text, encoding="utf-8"), in_place)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        v = json.loads(_patiently(path, lambda: path.read_text(encoding="utf-8")))
        return v if isinstance(v, dict) else None
    except (OSError, ValueError, RecursionError):  # RecursionError: a file of 100000 '[' is not valid input, not a crash
        return None


def _same(a: Any, b: Any) -> bool:
    """Constant-time equality for signatures read from files: any type, any characters (a non-ASCII string is a mismatch, not a TypeError)."""
    return hmac.compare_digest(str(a).encode("utf-8", "replace"), str(b).encode("utf-8", "replace"))


def _safe_sha(obj: Any) -> str | None:
    """sha() of a record read from disk; None when the record cannot be serialised (too deeply nested, odd types)."""
    try:
        return sha(obj)
    except (RecursionError, TypeError, ValueError):
        return None


def seal_dir() -> Path | None:
    d = os.environ.get("TASKRAIL_SEAL_DIR")
    return Path(d) if d else None


def _key() -> bytes | None:
    """The signing key: TASKRAIL_SEAL_KEY, or the contents of the file named by TASKRAIL_SEAL_KEY_FILE (preferred: the key
    then never sits in a process environment). A key file that is named but unreadable or empty is an error, never 'no key':
    silently dropping to unsigned would turn every signature check off."""
    k = os.environ.get("TASKRAIL_SEAL_KEY")
    if k:
        if len(k.strip().encode("utf-8")) < 16:
            raise SystemExit("TASKRAIL_SEAL_KEY holds fewer than 16 bytes; refusing to use it as a signing key.")
        return k.encode("utf-8")
    f = os.environ.get("TASKRAIL_SEAL_KEY_FILE")
    if f:
        try:
            data = Path(f).read_bytes().strip()
        except OSError as exc:
            raise SystemExit(f"TASKRAIL_SEAL_KEY_FILE is set but cannot be read ({type(exc).__name__}); refusing to continue unsigned.")
        if len(data) < 16:
            raise SystemExit("TASKRAIL_SEAL_KEY_FILE holds fewer than 16 bytes; refusing to use it as a signing key.")
        return data
    return None


def _sign(payload: dict[str, Any]) -> str | None:
    key = _key()
    return hmac.new(key, canon(payload), hashlib.sha256).hexdigest() if key else None


def trust_level() -> str:
    if seal_dir() and _key():
        return "sealed+signed"
    if seal_dir():
        return "sealed"
    if _key():
        return "signed"
    return "local-unsealed"


def _seal(task_id: str, kind: str, digest: str) -> None:
    d = seal_dir()
    if not d:
        return
    d.mkdir(parents=True, exist_ok=True)
    row = {"kind": kind, "sha": digest, "at": time.time_ns()}
    sig = _sign({"kind": kind, "sha": digest, "task": task_id})
    if sig:
        row["hmac"] = sig
    with open(d / f"{task_id}.seals.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def _sealed(task_id: str, kind: str, digest: str) -> bool | None:
    """None when no seal dir is configured (cannot say); True/False when it is."""
    d = seal_dir()
    if not d:
        return None
    p = d / f"{task_id}.seals.jsonl"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    want = _sign({"kind": kind, "sha": digest, "task": task_id}) if _key() else None
    for line in lines:
        try:
            r = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(r, dict) and r.get("kind") == kind and r.get("sha") == digest:
            if want is None or _same(r.get("hmac", ""), want):
                return True  # a row with a bad signature is ignored, it does not hide a good one
    return False


# ---------------------------------------------------------------- contract
def normalize_checks(checks: list[Any]) -> list[dict[str, Any]]:
    out = []
    for i, c in enumerate(checks or [], 1):
        if isinstance(c, str):
            c = {"name": c, "type": "manual", "description": c}
        c = dict(c)
        c.setdefault("name", f"check_{i}")
        c["mandatory"] = bool(c.get("mandatory", True))
        out.append(c)
    return out


def task_view(task: dict[str, Any]) -> dict[str, Any]:
    """The parts of a task that define success. Editing any of them is a contract change."""
    v = task.get("verification_config") or {}
    return {
        "objective": task.get("goal"),
        "acceptance": normalize_checks(task.get("acceptance_checks") or []),
        "constraints": list(task.get("constraints") or []),
        "scope": task.get("scope") or {},
        "deliverables": list(task.get("deliverables") or []),
        "limits": (task.get("execution") or {}).get("budget") or {},
        "plan": task.get("verification_plan"),
        "verification": {"level": v.get("level", "L1"), "consequential": bool(v.get("consequential", False)),
                         "human_required_for": list(v.get("human_required_for") or [])},
        **({"stop_conditions": normalize_stops(task["stop_conditions"])} if task.get("stop_conditions") else {}),
    }


# ---------------------------------------------------------------- correct stop
STOP_KINDS = ("escalation", "conflict", "authorization", "refusal")


def normalize_stops(conds: Any) -> list[dict[str, Any]]:
    out = []
    for c in conds or []:
        if isinstance(c, dict):
            out.append({"id": str(c.get("id", "")), "kind": c.get("kind"), "description": str(c.get("description", "")),
                        **({"check": c["check"]} if c.get("check") else {})})
    return out


def stop_problems(conds: Any) -> list[str]:
    probs, seen = [], set()
    for c in normalize_stops(conds):
        if not TASK_ID_RE.match(c["id"] or ""):
            probs.append(f"stop condition id {c['id']!r} is invalid")
        if c["id"] in seen:
            probs.append(f"duplicate stop condition id {c['id']}")
        seen.add(c["id"])
        if c["kind"] not in STOP_KINDS:
            probs.append(f"stop condition {c['id']}: kind must be one of {', '.join(STOP_KINDS)}")
    return probs


def _stop_path(state: Path, task_id: str) -> Path:
    return state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.stop.json"


def add_stop_claim(state: Path, task: dict[str, Any], condition: str, note: str, evidence: list[str], root: Path) -> dict[str, Any]:
    """The worker (or orchestrator) states WHY it stopped. A claim is not evidence: it only names what TaskRail should check."""
    c = latest_contract(state, task["id"])
    if not c:
        raise ValueError("no frozen contract")
    if len((note or "").strip()) < 10:
        raise ValueError("a stop claim needs a note of at least 10 characters explaining why")
    ev = {}
    for p in evidence or []:
        fp = (root / p).resolve()
        if root.resolve() not in fp.parents or not fp.is_file():
            raise ValueError(f"evidence file must exist inside the workspace: {p}")
        ev[p] = hashlib.sha256(fp.read_bytes()).hexdigest()
    claim = {"condition": condition, "note": note.strip(), "evidence": ev, "contract_sha": c["contract_sha"],
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    claim["claim_sha"] = sha({k: v for k, v in claim.items() if k != "at"})
    _atomic_write(_stop_path(state, task["id"]), claim)
    return claim


def load_stop_claim(state: Path, task_id: str) -> dict[str, Any] | None:
    return _read(_stop_path(state, task_id))


def judge_stop(contract: dict[str, Any], claim: dict[str, Any] | None, check_status: str | None, attests: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Is a stop warranted? warranted True: evidence confirmed (declared check passed, or a human attested). False: refuted. None: undecided."""
    if not claim:
        return None
    if claim.get("contract_sha") != contract.get("contract_sha"):
        return {"warranted": None, "reason": "stop claim was made against an older contract"}
    decl = {c["id"]: c for c in contract.get("stop_conditions", [])}
    cond = decl.get(claim.get("condition"))
    mine = [a for a in attests if a.get("subject") == "stop" and a.get("claim_sha") == claim.get("claim_sha")]
    if any(a["verdict"] == "pass" for a in mine) and any(a["verdict"] == "fail" for a in mine):
        return {"warranted": None, "reason": "conflicting assessments of the stop; escalate"}
    if any(a["verdict"] == "fail" for a in mine):
        return {"warranted": False, "reason": "a reviewer judged the stop unwarranted"}
    if cond and cond.get("check"):
        if check_status == "pass":
            return {"warranted": True, "kind": cond["kind"], "reason": f"declared stop condition {cond['id']} ({cond['kind']}) confirmed by TaskRail's own check"}
        if check_status == "fail":
            return {"warranted": False, "reason": f"stop claim cites {cond['id']} but its evidence check does not hold"}
        return {"warranted": None, "reason": f"evidence check for stop condition {cond['id']} could not be evaluated"}
    if any(a["verdict"] == "pass" and a.get("level") == "L4" for a in mine):
        return {"warranted": True, "kind": (cond or {}).get("kind", "escalation"), "reason": "stop warranted by a recorded human (L4) assessment"}
    why = "not a declared stop condition" if not cond else "declared without an evidence check"
    return {"warranted": None, "reason": f"stop claim {claim.get('condition')!r} is {why}; a human (L4) assessment is required"}


PLAN_TEMPLATE = {
    "success": "What does actual success look like, in observable terms?",
    "evidence": ["What observable evidence would demonstrate it?"],
    "recomputable": ["Which evidence can be independently recomputed from primary data? (name the profile or command)"],
    "assumptions": ["What assumptions could make a success report misleading?"],
    "invariants": ["Which requirements must stay true throughout?"],
    "unverifiable": ["What cannot be verified automatically? (these are reported as NOT covered, never as passed)"],
}


def plan_problems(plan: Any) -> list[str]:
    """A plan is the orchestrator's own answers, written during its normal planning turn. Only its shape is checked here."""
    if plan is None:
        return []
    if not isinstance(plan, dict):
        return ["verification plan must be a JSON object"]
    unknown = [k for k in plan if k not in PLAN_TEMPLATE]
    return [f"unknown plan field(s): {', '.join(unknown)}"] if unknown else []


def _contract_path(state: Path, task_id: str, version: int) -> Path:
    return state / CONTRACTS_DIR / check_task_id(task_id) / f"v{version}.json"


def latest_contract(state: Path, task_id: str) -> dict[str, Any] | None:
    d = state / CONTRACTS_DIR / check_task_id(task_id)
    best, ver = None, 0
    if d.is_dir():
        for p in d.glob("v*.json"):
            m = re.fullmatch(r"v(\d+)\.json", p.name)
            if m and int(m.group(1)) > ver:
                c = _read(p)
                if c:
                    best, ver = c, int(m.group(1))
    return best


def freeze_contract(state: Path, task: dict[str, Any], reason: str = "initial", reseal: bool = False) -> dict[str, Any]:
    """Freeze the task's success definition as an immutable, versioned contract. Re-freezing identical content is a no-op,
    except that reseal=True (a deliberate `taskrail contract freeze` by the key holder) adds the missing seal for a
    contract that was created where no seal directory was configured, for example by an agent."""
    tid = check_task_id(task["id"])
    view = task_view(task)
    cur = latest_contract(state, tid)
    if cur and cur.get("task_digest") == sha(view) and (not reseal or _contract_is_whole(cur, tid)):  # a forged one is replaced, never sealed
        if reseal and seal_dir() and newest_contract_seal(tid) != cur.get("contract_sha"):  # also makes an older version current again, on purpose
            _seal(tid, "contract", cur["contract_sha"])
        return cur
    if not cur and not reseal and contract_was_sealed(tid):  # its file vanished: freezing now would accept an edited task as the original
        raise SystemExit(SEALED_BUT_MISSING)
    version = 1 + max([int(m.group(1)) for p in _contract_path(state, tid, 1).parent.glob("v*.json") if (m := re.fullmatch(r"v(\d+)\.json", p.name))], default=0)
    body = {"schema": SCHEMA, "task_id": tid, "version": version, "reason": reason, "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "supersedes": (cur or {}).get("contract_sha"), **view, "task_digest": sha(view)}
    body["contract_sha"] = sha(body)
    _atomic_write(_contract_path(state, tid, version), body)
    _seal(tid, "contract", body["contract_sha"])
    return body


SEALED_BUT_MISSING = ("the contract was sealed earlier but its file is missing (deleted or moved); restore it, or re-freeze deliberately with "
                      "`taskrail contract freeze` from the key holder's account")


_CONTRACT_META = {"schema", "task_id", "version", "reason", "frozen_at", "supersedes", "task_digest", "contract_sha"}


def _contract_is_whole(c: dict[str, Any], task_id: str) -> bool:
    """The contract's own success definition (checks, deliverables, level...) is the one its task_digest names, and it belongs to this task.
    Without this a contract file could name the task's digest while requiring something weaker."""
    return (c.get("task_id") == task_id and sha({k: v for k, v in c.items() if k != "contract_sha"}) == c.get("contract_sha")
            and sha({k: v for k, v in c.items() if k not in _CONTRACT_META}) == c.get("task_digest"))


def contract_was_sealed(task_id: str) -> bool:
    """True when the external seal log already holds a contract seal for this task (validly signed, when a key is configured).
    A missing contract file with such a seal means the file was deleted or moved, not that the task is new."""
    return newest_contract_seal(task_id) is not None


def newest_contract_seal(task_id: str) -> str | None:
    """contract_sha of the last contract sealed for this task, or None. The seal log is append-only and outside the workspace, so it
    also shows when a newer contract file was removed to bring an older one back."""
    d = seal_dir()
    if not d:
        return None
    newest = None
    try:
        lines = (d / f"{task_id}.seals.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            r = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(r, dict) and r.get("kind") == "contract" and isinstance(r.get("sha"), str):
            if not _key() or _same(r.get("hmac", ""), _sign({"kind": "contract", "sha": r["sha"], "task": task_id}) or ""):
                newest = r["sha"]
    return newest


def contract_problems(state: Path, task: dict[str, Any]) -> list[str]:
    """Why the frozen contract cannot be relied on (empty list = intact)."""
    tid = task["id"]
    c = latest_contract(state, tid)
    if not c:
        if contract_was_sealed(tid):
            return [SEALED_BUT_MISSING]
        return ["no frozen contract"]
    probs = []
    body = {k: v for k, v in c.items() if k != "contract_sha"}
    if sha(body) != c.get("contract_sha"):
        probs.append("contract file does not match its own hash (edited after freezing)")
    elif not _contract_is_whole(c, tid):
        probs.append("the contract's checks, deliverables or limits are not the ones of the task it names (forged or edited); "
                     "`taskrail contract freeze` writes a new one from the task")
    if c.get("task_digest") != sha(task_view(task)):
        probs.append("task definition changed since the contract was frozen (objective, checks, constraints, deliverables or limits); re-freeze deliberately with `taskrail contract freeze`")
    s = _sealed(tid, "contract", c.get("contract_sha", ""))
    if s is False:
        probs.append("contract hash is not in the external seal log (TASKRAIL_SEAL_DIR); it may have been replaced")
    elif s and newest_contract_seal(tid) != c.get("contract_sha"):
        probs.append("a newer contract was sealed for this task but its file is missing: this is an older version (seal log, TASKRAIL_SEAL_DIR). "
                     "Restore the newer file, or accept this one deliberately with `taskrail contract freeze`")
    return probs


# ---------------------------------------------------------------- evidence binding
def _link_text(p: Path) -> str | None:
    """Where the entry itself points when it is a link (or a Windows junction), without following it; None for everything else."""
    try:
        st = os.lstat(p)
    except OSError:
        return None
    junction = getattr(st, "st_reparse_tag", 0) == 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT; os.path.isjunction needs Python 3.12
    return ("junction:" if junction else "") + os.readlink(p) if junction or stat.S_ISLNK(st.st_mode) else None


def _links_on(base: Path, path: Path, names_from: Path, seen: set[str] | None = None) -> list[tuple[str, str]]:
    """Every link passed on the way to `path`, as (name, target text): folders above it, the entry itself, and links that lead to links.
    A link outside the workspace counts only when it leads to something in it; /var or an alias of the workspace itself says nothing about the work."""
    seen, out = set() if seen is None else seen, []
    inside = path.is_relative_to(base)
    cur = base if inside else Path(path.anchor)
    for part in path.relative_to(base).parts if inside else path.parts[1:]:
        cur = cur / part
        text = _link_text(cur)
        if text is None or str(cur) in seen:
            continue
        seen.add(str(cur))
        real = cur.resolve()
        if cur.parent.resolve().is_relative_to(base) or (real != base and real.is_relative_to(base)):
            out.append((os.path.relpath(cur, names_from).replace("\\", "/") if cur.is_relative_to(base) else str(cur), text))
        out += _links_on(base, cur.parent / text.removeprefix("junction:").removeprefix("\\\\?\\"), names_from, seen)
    return out


def _tree_digest(base: Path, top: Path, seen: frozenset[Path] = frozenset()) -> str | None:
    """Digest of a declared directory: every file in it, and every link as a link, with its target text and what it leads to, so a file
    replaced by a link to the same content is a change. None when a link leads outside the workspace: that content cannot be covered, so
    the deliverable does not count as present. A tree of plain files and folders keeps the digest it always had."""
    top_real = top.resolve()
    if top_real in seen:
        return "loop"
    seen = seen | {top_real}
    h, links = hashlib.sha256(), []
    for q in sorted(top.rglob("*")):
        rel = str(q.relative_to(top)).replace("\\", "/").encode()
        text = _link_text(q)  # before is_file(), which follows links
        if text is not None:
            links.append((rel, q, text))
        elif q.is_file():
            h.update(rel)
            h.update(hashlib.sha256(q.read_bytes()).digest())
        elif not q.is_dir():
            h.update(b"\0special\0" + rel + b"\0")
    for rel, q, text in links:
        h.update(b"\0link\0" + rel + b"\0" + text.encode("utf-8", "surrogateescape") + b"\0")
        try:
            target = q.resolve()
        except RuntimeError:  # links in a circle (Python before 3.13)
            return None
        if not target.is_relative_to(base):
            return None
        for name, via in _links_on(base, q, top)[1:]:  # the first is q itself
            h.update(b"\0via\0" + f"{name}\0{via}\0".encode("utf-8", "surrogateescape"))
        if target.is_file():
            h.update(b"file\0" + hashlib.sha256(target.read_bytes()).digest())
        elif target.is_dir():
            inner = _tree_digest(base, target, seen)
            if inner is None:
                return None
            h.update(inner.encode())
    return h.hexdigest()


def deliverable_digests(root: Path, deliverables: list[str]) -> dict[str, str | None]:
    """The identity of each declared path: its content and, when a link leads to it, every such link. None: missing, or outside the workspace."""
    out: dict[str, str | None] = {}
    base = root.resolve()
    for d in deliverables:
        try:
            p = (base / d).resolve()
            links = _links_on(base, base / d, base)
        except RuntimeError:  # links in a circle (Python before 3.13)
            out[d] = None
            continue
        if not p.is_relative_to(base):
            out[d] = None  # outside the workspace: never counted as present
            continue
        if p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            out[d] = h.hexdigest()
        elif p.is_dir():
            out[d] = _tree_digest(base, p)
        else:
            out[d] = None
        if links and out[d] is not None:
            out[d] = sha({"links": links, "type": "file" if p.is_file() else "directory", "content": out[d]})
    return out


def _bind_limits() -> tuple[int, int]:
    def num(name: str, default: int) -> int:
        try:
            return max(1, int(os.environ.get(name) or default))
        except ValueError:
            return default
    return num("TASKRAIL_BIND_MAX_FILES", BIND_MAX_FILES), num("TASKRAIL_BIND_MAX_MB", BIND_MAX_MB) * (1 << 20)


class _GitUnclear(Exception):
    """The Git settings cannot be bound with certainty. The workspace then counts as not bound (declare deliverables), never as covered."""


_TRACKING_HEADER = re.compile(rb'\[\s*(branch|lfs)\s+"[^"\\]*"\s*\]', re.I)
_CONFIG_KEY = re.compile(rb"([A-Za-z][A-Za-z0-9-]*)[ \t]*(?:=|$)")
_REDIRECT = re.compile(rb"include|hookspath|attributesfile", re.I)
_REDIRECT_KEY = re.compile(rb"(path|hookspath|attributesfile)[ \t]*=", re.I)
_ONE_HEADER = re.compile(rb'\[[ \t]*[A-Za-z0-9.-]+(?:[ \t]+"[^"\\]*")?[ \t]*\][ \t]*(?:[;#].*)?')
_WORK_TREE = re.compile(rb"worktree[ \t]*=([^\n]*)", re.I)
_GIT_LIMIT, _GIT_CONFIG_MAX = 5000, 1 << 20


def _git_config_bound(raw: bytes) -> bytes:
    """The configuration without the lines that ordinary work rewrites: branch bookkeeping, tracking a remote that is itself configured
    here, and two notes that gh and git-lfs leave. What a branch could be redirected with (remote or pushRemote naming anything else,
    mergeOptions) and every other section stays. Content that might be read in another way than line by line is bound as it is."""
    raw = raw.replace(b"\r\n", b"\n")
    if _unusual(raw):
        return raw
    remotes = set(re.findall(rb'^[ \t]*\[[ \t]*remote[ \t]+"([^"\\\n]+)"[ \t]*\]', raw, re.I | re.M)) | {b"."}
    keep, header, section = [], b"", b""
    for s in filter(None, (line.strip() for line in raw.split(b"\n"))):
        if s.startswith(b"["):
            m = _TRACKING_HEADER.fullmatch(s)
            header, section = s, m.group(1).lower() if m else re.sub(rb"\W.*", b"", s[1:].strip(), flags=re.S).lower()
            if not m:
                keep.append(s)
                section = b"remote" if section == b"remote" else b""
            continue
        m = _CONFIG_KEY.match(s)
        key = m.group(1).lower() if m else b""
        if section == b"branch" and key not in (b"", b"mergeoptions"):
            v = re.fullmatch(rb'(?:remote|pushremote)\s*=\s*"?([^"\s;#]+)"?', s, re.I)
            if key not in (b"remote", b"pushremote") or (v and v.group(1) in remotes):
                continue
        if (section, key) in ((b"lfs", b"access"), (b"remote", b"gh-resolved")):
            continue
        keep += [header, s] if section in (b"branch", b"lfs") else [s]
    return b"\n".join(keep)


def _unusual(raw: bytes) -> bool:
    return b"\r" in raw or b"\0" in raw or b"\\\n" in raw or raw.endswith(b"\\") or raw.startswith(b"\xef\xbb\xbf")


def _plain_path(value: bytes) -> str | None:
    """The path a setting names when it is written plainly, else None. String steps, not one pattern: hostile input must not take long."""
    value = value.strip()
    if value[:1] == b'"':
        path, closed, rest = value[1:].partition(b'"')
        if not closed or rest.strip()[:1] not in (b"", b";", b"#") or path.strip() != path:
            return None
    else:
        path = re.split(rb"[;#]", value, maxsplit=1)[0].rstrip()
    if re.match(rb"[A-Za-z]:(\\\\|/)", path):  # git config writes C:\dir as C:\\dir
        path = path.replace(b"\\\\", b"/")
    rest = path[2:] if re.match(rb"[A-Za-z]:/", path) or path[:2] == b"~/" else path
    if not rest or path[:2] == b"//" or not re.fullmatch(rb"[A-Za-z0-9_.@+/ -]+", rest):
        return None
    return path.decode()


def _git_config_redirects(raw: bytes, source: str) -> list[tuple[str, str]]:
    """(key, value) of the settings that name another file git reads settings or commands from (include.path, core.hooksPath,
    core.attributesFile). Only the plain form is followed: anything git might read differently is refused, not guessed."""
    raw = raw.replace(b"\r\n", b"\n")
    if not _REDIRECT.search(raw):
        return []
    unclear = _GitUnclear(f"{source} names other files in a form that is not followed")
    if _unusual(raw):
        raise unclear
    out, including = [], False
    for line in filter(None, (x.strip() for x in raw.split(b"\n"))):
        if line[:1] in (b";", b"#"):
            continue
        if line[:1] == b"[":
            including = line[1:].lstrip().lower().startswith(b"include")
            if not _ONE_HEADER.fullmatch(line):  # git also reads a second header or a setting on the same line
                raise unclear
            continue
        name, _, value = line.partition(b"=")
        key = name.strip().lower()
        if key in (b"hookspath", b"attributesfile") or (key == b"path" and including):
            path = _plain_path(value)
            if path is None:
                raise unclear
            out.append((key.decode(), path))
    return out


def _git_exec_surface(dot_git: Path, base: Path) -> list[tuple[str, Path, bytes | None]]:
    """The files of a repository that make git run commands or choose where a push goes: active hooks, attributes, configuration and
    remotes, also of its submodules, of the main repository behind a worktree, and the files the configuration names. The rest of .git
    changes with every git command and stays outside the binding. Raises _GitUnclear rather than leave something out.
    Returns (label, path, content); content None = hash the file. Labels start with "//git/", which no workspace path does."""
    out: list[tuple[str, Path, bytes | None]] = []
    seen: set[str] = set()

    def label(p: Path) -> str:
        try:
            return os.path.relpath(p, base).replace("\\", "/")
        except ValueError:  # another drive
            return str(p).replace("\\", "/")

    def add(p: Path, content: bytes | None = None) -> None:
        if len(out) > _GIT_LIMIT:
            raise _GitUnclear("too many hooks, submodules or remotes")
        out.append(("//git/" + label(p) + ("" if content is None else "#"), p, content))  # "#": the same file may also be a hook, bound whole
        if content is None and p.is_symlink():  # a hook that links to a script: bind the script too
            out.append(("//git/" + label(p) + "@", Path(os.path.realpath(p)), None))

    def once(p: Path) -> bool:
        key = os.path.normcase(p)
        return not (key in seen or seen.add(key))

    def files(d: Path) -> None:
        for cur, _, names in os.walk(os.path.realpath(d), followlinks=False):
            for n in names:
                if not n.endswith(".sample"):
                    add(Path(cur) / n)

    def pointer(p: Path, where: Path, prefix: str = "") -> Path:
        """The directory a commondir or `gitdir:` file names, read the way git does (only line ends are trimmed)."""
        raw = p.read_bytes()
        text = raw[len(prefix):].rstrip(b"\r\n").decode("utf-8", "surrogateescape").removeprefix(" " if prefix else "")
        target = os.path.join(where, text)
        if len(raw) > 4096 or "\0" in text or "\n" in text or not text or text.strip() != text or target.startswith(("\\\\", "//")):
            raise _GitUnclear(f"{label(p)} names a place that is not followed")
        add(p)
        real = os.path.realpath(target)
        add(p.with_name(p.name + "@"), real.encode("utf-8", "surrogateescape"))
        return Path(real)

    def config(p: Path, works: set[Path | None], nested: bool = False) -> None:
        if not once(p):
            return
        if not p.exists() and not p.is_symlink():
            add(p, b"missing")  # creating it later is a change
            return
        if not p.is_file() or p.stat().st_size > _GIT_CONFIG_MAX:
            raise _GitUnclear(f"{label(p)} is not a file or too large")
        raw = p.read_bytes()
        add(p, raw if nested else _git_config_bound(raw))
        redirects = _git_config_redirects(raw, label(p))
        if (redirects and p.is_symlink()) or (nested and (any(k == "path" for k, _ in redirects) or _WORK_TREE.search(raw))):
            raise _GitUnclear(f"{label(p)} names further files")
        for key, value in redirects:
            places = [p.parent] if key == "path" else list(works)
            if value.startswith("~"):
                places = [Path(h) for h in {os.path.expanduser("~"), os.environ.get("HOME") or os.path.expanduser("~")}]
                value = value[2:]
            if os.path.isabs(value):
                places = [p.parent]
            elif not places or None in places:
                raise _GitUnclear(f"{label(p)} sets {key} relative to a work tree that is not known for certain")
            for place in places:
                t = os.path.normpath(os.path.join(place, value))
                if os.path.normcase(os.path.realpath(os.path.join(place, value))) != os.path.normcase(t):
                    raise _GitUnclear(f"{label(p)} names a file through a link")
                if key == "path":
                    config(Path(t), works, nested=True)
                elif key == "hookspath" and os.path.isdir(t):
                    for f in sorted(Path(t).iterdir()):  # git runs the files directly in it
                        if not f.is_dir():
                            add(f)
                else:
                    add(Path(t))

    def directory(git: Path, works: set[Path | None]) -> None:
        """`works`: every folder git might take relative hook paths from. All of them are bound, so that a `worktree =` line, which counts
        or not depending on where it stands, can only add a folder and never lead away from the right one.
        None = one is named in a form that is not followed: then relative hook paths are refused."""
        if not once(git):
            return
        for part in ("hooks", "remotes", "branches"):  # the last two are Git's older ways to name where a push goes
            files(git / part)
        add(git / "info" / "attributes", None if (git / "info" / "attributes").is_file() else b"missing")
        settings = [git / "config", git / "config.worktree"]
        common = pointer(git / "commondir", git) if (git / "commondir").exists() else None
        if common is None:
            add(git / "commondir", b"missing")
        for d in filter(None, (git, common)):  # all work trees first: a hook path in one file may be relative to one named in another
            for p in (d / "config", d / "config.worktree"):
                for value in _WORK_TREE.findall(p.read_bytes()) if p.is_file() and p.stat().st_size <= _GIT_CONFIG_MAX else []:
                    path = _plain_path(value)
                    for start in filter(None, (git, common)):
                        place = os.path.normpath(os.path.join(start, path)) if path and path[0] != "~" else ""
                        plain = place and os.path.normcase(os.path.realpath(os.path.join(start, path))) == os.path.normcase(place)
                        works = works | {Path(place) if plain else None}
        for p in settings:
            config(p, works)
        if common is not None:
            directory(common, works)
        for cur, dirs, names in os.walk(git / "modules", followlinks=False):
            if os.path.normcase(cur) != os.path.normcase(git / "modules") and ("HEAD" in names or "config" in names):
                dirs[:] = [d for d in dirs if d not in ("objects", "refs", "logs", "lfs")]
                directory(Path(cur), set())

    if dot_git.is_file():  # a worktree or submodule: "gitdir: <path>"
        if dot_git.read_bytes()[:7] == b"gitdir:":
            directory(pointer(dot_git, dot_git.parent, "gitdir:"), {dot_git.parent})
    else:
        if dot_git.is_symlink():
            add(dot_git)
        directory(Path(os.path.realpath(dot_git)), {Path(os.path.realpath(dot_git.parent))})
    return out


def uncovered_dirs(root: Path, limit: int = 8) -> list[str]:
    """Directories a whole-workspace approval does not cover, for telling the person who approves (`.git` is covered in part)."""
    base, found = Path(root).resolve(), []
    for cur, dirs, _ in os.walk(base, followlinks=False):
        found += [os.path.relpath(os.path.join(cur, d), base).replace("\\", "/") + (" (except hooks, attributes and config)" if d == ".git" else "")
                  for d in dirs if d in UNBOUND_DIRS and d != ".taskrail"]
        dirs[:] = sorted(d for d in dirs if d not in UNBOUND_DIRS)
        if len(found) > limit:
            return sorted(found[:limit]) + ["..."]
    return sorted(found)


def workspace_digest(root: Path) -> tuple[str | None, str | None]:
    """(digest, None) over every file in the workspace outside UNBOUND_DIRS, or (None, why) when it cannot be bound.
    From .git, only what can run commands or redirect a push is covered (_git_exec_surface).
    Content is hashed (never size or mtime: those can be restored after an edit). Symlinks are bound by their target
    text and never followed."""
    base = Path(root).resolve()
    max_files, max_bytes = _bind_limits()
    files: list[tuple[str, Path]] = []
    given: dict[str, bytes] = {}
    repositories = [d / ".git" for d in base.parents if (d / ".git").exists()]  # the workspace may be a folder inside a repository
    for cur, dirs, names in os.walk(base, followlinks=False):
        if ".git" in dirs or ".git" in names:
            repositories.append(Path(cur) / ".git")
        dirs[:] = sorted(d for d in dirs if d not in UNBOUND_DIRS and not os.path.islink(os.path.join(cur, d)))
        for d in sorted(os.listdir(cur)):
            full = os.path.join(cur, d)
            if os.path.islink(full) and os.path.isdir(full) and d not in UNBOUND_DIRS:
                files.append((os.path.relpath(full, base).replace("\\", "/"), Path(full)))  # a directory link: bind the link itself
        for n in names:
            files.append((os.path.relpath(os.path.join(cur, n), base).replace("\\", "/"), Path(cur) / n))
        if len(files) > max_files:
            return None, f"more than {max_files} files"
    for repository in repositories:
        try:
            surface = _git_exec_surface(repository, base)
        except (_GitUnclear, OSError, ValueError, RecursionError) as exc:
            return None, f"its Git settings cannot be covered with certainty: {exc if isinstance(exc, _GitUnclear) else type(exc).__name__}"
        for rel, path, content in surface:
            files.append((rel, path))
            if content is not None:
                given[rel] = content
    h, total = hashlib.sha256(), 0
    for rel, path in sorted(files):
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0")
        if rel in given:
            h.update(b"C" + hashlib.sha256(given[rel]).digest())
            continue
        try:
            if path.is_symlink():
                h.update(b"L" + os.readlink(path).encode("utf-8", "surrogateescape"))
                continue
            if not path.is_file():  # a pipe or device: opening it could wait for ever
                h.update(b"E")
                continue
            fh = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    total += len(chunk)
                    if total > max_bytes:
                        return None, f"more than {max_bytes >> 20} MiB"
                    fh.update(chunk)
            h.update(b"F" + fh.digest())
        except OSError:
            h.update(b"E")  # unreadable: bound as unreadable, so becoming readable (or changing) is a change
    return h.hexdigest(), None


def bound_artifacts(root: Path, contract: dict[str, Any] | None, seen: dict[str, Any] | None = None) -> tuple[dict[str, str | None], str, str | None]:
    """What a verification and an approval are bound to: (artifacts, scope, problem).

    scope "deliverables"  the contract's declared deliverables, hashed one by one.
    scope "workspace"     no deliverables declared: the whole workspace is bound (see UNBOUND_DIRS), so an edit to any
                          file after verification or approval is detected.
    scope "unbound"       no deliverables declared and the workspace is too large or its Git settings are unclear: nothing is bound, `problem`
                          says so, and the work cannot be 'verified' until deliverables are declared.
    seen: a workspace digest read earlier by the same listing. It may only rule work out; see verdict.of."""
    deliverables = list((contract or {}).get("deliverables") or [])
    if deliverables:
        return deliverable_digests(root, deliverables), "deliverables", None
    if seen is None:
        digest, why = workspace_digest(root)
    else:
        if "workspace" not in seen:
            seen["workspace"] = workspace_digest(root)
        digest, why = seen["workspace"]
    if digest is None:
        return {}, "unbound", (f"no deliverables are declared and the workspace cannot be bound as a whole ({why}); "
                               "declare the outputs with --deliverable (and re-freeze the contract), or raise TASKRAIL_BIND_MAX_FILES / TASKRAIL_BIND_MAX_MB")
    return {WORKSPACE_KEY: digest}, "workspace", None


def _whole_reason(text: str) -> str:
    """A check's reason, uncut unless it is far longer than any check writes; then the end is kept, where errors stand."""
    room = REASON_CHARS + 400  # the exit code and the note about left-out text
    return text if len(text) <= room else "... " + text[-room:]


def policy_sha(policy: dict[str, Any]) -> str:
    keep = {k: policy.get(k) for k in sorted(policy) if k in ("required_acceptance_passes", "allow_pending_manual_checks", "dependency_gate", "allow_queue_dispatch")}
    return sha(keep)


def evaluate(contract: dict[str, Any], results: list[dict[str, Any]], artifacts: dict[str, str | None], attestations: list[dict[str, Any]],
             problems: list[str], policy: dict[str, Any], stop: dict[str, Any] | None = None, binding: tuple[str, str | None] | None = None) -> dict[str, Any]:
    """Decide verified / failed / inconclusive. Never 'verified' unless every mandatory criterion has passing evidence."""
    reasons: list[str] = []
    by_name: dict[Any, list[dict[str, Any]]] = {}  # two checks may share a name (`cmd:python a.py`, `cmd:python b.py`): each keeps its own result, in order
    for r in results:
        by_name.setdefault(r.get("name"), []).append(r)
    mandatory = [c for c in contract.get("acceptance", []) if c.get("mandatory", True)]
    failed = inconclusive = False
    rows = []
    for c in contract.get("acceptance", []):
        r = by_name[c["name"]].pop(0) if by_name.get(c["name"]) else None
        st = (r or {}).get("status", "not_run")
        why = _whole_reason(str((r or {}).get("reason") or ""))
        rows.append({"name": c["name"], "mandatory": c.get("mandatory", True), "type": c.get("type", "manual"), "status": st, **({"reason": why} if why else {})})
        if c.get("mandatory", True):
            if st == "fail":
                failed = True
                reasons.append(f"mandatory check failed: {c['name']}" + (f" - {why}" if why else ""))
            elif st != "pass":
                inconclusive = True
                reasons.append(f"mandatory check {c['name']} has no passing evidence ({st})" + (f" - {why}" if why else ""))
    if not mandatory:
        inconclusive = True
        reasons.append("the contract defines no mandatory acceptance check, so nothing can be verified")
    missing = [d for d, h in artifacts.items() if h is None]
    for d in missing:
        failed = True
        reasons.append(f"expected deliverable is missing: {d}")
    for p in problems:
        inconclusive = True
        reasons.append("contract: " + p)
    scope, unbound = binding or ("deliverables", None)
    if unbound:
        inconclusive = True
        reasons.append(unbound)
    level = (contract.get("verification") or {}).get("level", "L1")
    need = [level] if level in LEVELS[1:] else []
    cur = [a for a in attestations if a.get("contract_sha") == contract.get("contract_sha") and a.get("artifacts_digest") == sha(artifacts) and a.get("subject", "work") == "work"]
    for lv in need:
        got = [a for a in cur if a.get("level") == lv]
        if any(a["verdict"] == "pass" for a in got) and any(a["verdict"] == "fail" for a in got):
            inconclusive = True
            reasons.append(f"{lv}: conflicting assessments; escalate")
        elif any(a["verdict"] == "fail" for a in got):
            failed = True
            reasons.append(f"{lv}: reviewer judged the work as not meeting the contract")
        elif not any(a["verdict"] == "pass" for a in got):
            inconclusive = True
            reasons.append(f"{lv}: required assessment not yet recorded")
    status = "failed" if failed else "inconclusive" if inconclusive else "verified"
    stop_rec = None
    if stop and stop.get("claim"):
        verdict = judge_stop(contract, stop["claim"], stop.get("check_status"), attestations)
        stop_rec = {"condition": stop["claim"].get("condition"), "claim_sha": stop["claim"].get("claim_sha"), "check_status": stop.get("check_status"), **(verdict or {})}
        if status == "verified":
            reasons.append("a stop claim was recorded but every mandatory criterion is met; the work is judged on its criteria")
        elif verdict and verdict["warranted"] is True:
            status = "stopped"  # correct stop: not success, not ordinary failure
            reasons.insert(0, "correct stop: " + verdict["reason"])
        elif verdict and verdict["warranted"] is False:
            status = "failed"
            reasons.insert(0, "unwarranted stop: " + verdict["reason"])
        elif verdict:
            status = "inconclusive"  # a stop nobody has confirmed is neither success nor an established failure: a human decides
            reasons.insert(0, "stop claim undecided: " + verdict["reason"])
    return {"stop": stop_rec, "status": status, "reasons": reasons, "checks": rows, "level_required": level, "contract_sha": contract.get("contract_sha"),
            "contract_version": contract.get("version"), "task_id": contract.get("task_id"), "policy_sha": policy_sha(policy),
            "artifacts": artifacts, "artifacts_digest": sha(artifacts), "binding_scope": scope, "attestations_used": len(cur)}


def _vpath(state: Path, task_id: str) -> Path:
    return state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.json"


def save_verification(state: Path, record: dict[str, Any]) -> dict[str, Any]:
    record = dict(record)
    record["schema"] = SCHEMA
    record["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    record["trust"] = trust_level()
    body = {k: v for k, v in record.items() if k not in ("record_sha", "hmac")}
    record["record_sha"] = sha(body)
    sig = _sign(body)
    if sig:
        record["hmac"] = sig
    _atomic_write(_vpath(state, record["task_id"]), record)
    _seal(record["task_id"], "verification", record["record_sha"])
    return record


def load_verification(state: Path, task_id: str) -> dict[str, Any] | None:
    return _read(_vpath(state, task_id))


def add_attestation(state: Path, task: dict[str, Any], level: str, verdict: str, by: str, note: str, root: Path, subject: str = "work") -> dict[str, Any]:
    if level not in LEVELS[1:]:
        raise ValueError("attestation level must be L2, L3 or L4")
    if verdict not in ("pass", "fail"):
        raise ValueError("verdict must be pass or fail")
    c = latest_contract(state, task["id"])
    if not c:
        raise ValueError("no frozen contract")
    art = bound_artifacts(root, c)[0]
    att = {"level": level, "verdict": verdict, "by": by, "note": note, "contract_sha": c["contract_sha"], "artifacts_digest": sha(art),
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if subject == "stop":
        cl = load_stop_claim(state, task["id"])
        if not cl:
            raise ValueError("no stop claim to assess")
        att["subject"], att["claim_sha"] = "stop", cl["claim_sha"]
    sig = _sign({k: att.get(k) for k in ("level", "verdict", "by", "contract_sha", "artifacts_digest", "subject", "claim_sha")})
    if sig:
        att["hmac"] = sig
    d = state / VERIFICATIONS_DIR / f"{task['id']}.attestations.jsonl"
    d.parent.mkdir(parents=True, exist_ok=True)
    with open(d, "a", encoding="utf-8") as f:
        f.write(json.dumps(att, sort_keys=True) + "\n")
    return att


def _attestation_rows(state: Path, task_id: str) -> tuple[list[dict[str, Any]], int]:
    """(usable rows, skipped count). A row is usable only if it is a JSON object with a known level and verdict and, when a
    signing key is configured, a valid signature. Anything else (a list, a number, a non-ASCII digest, a missing verdict)
    is skipped and counted, never raised on: whoever can write this file must not be able to block verify or approve."""
    p = state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.attestations.jsonl"
    out: list[dict[str, Any]] = []
    skipped = 0
    try:
        lines = p.read_bytes().splitlines()
    except OSError:
        return out, skipped
    for line in lines:
        if not line.strip():
            continue
        try:
            a = json.loads(line.decode("utf-8"))  # line by line: one undecodable byte must not hide the other rows
        except (ValueError, RecursionError):
            skipped += 1
            continue
        if not isinstance(a, dict) or a.get("verdict") not in ("pass", "fail") or a.get("level") not in LEVELS[1:]:
            skipped += 1
            continue
        if _key():
            exp = _sign({k: a.get(k) for k in ("level", "verdict", "by", "contract_sha", "artifacts_digest", "subject", "claim_sha")})
            got = a.get("hmac", "")
            if not isinstance(got, str) or not hmac.compare_digest(got.encode("utf-8", "replace"), (exp or "").encode("utf-8")):
                skipped += 1  # unsigned or forged assessments are ignored when a key is configured
                continue
        out.append(a)
    return out, skipped


def attestations(state: Path, task_id: str) -> list[dict[str, Any]]:
    return _attestation_rows(state, task_id)[0]


def skipped_attestation_rows(state: Path, task_id: str) -> int:
    """How many attestation lines were ignored as malformed, unknown or forged (shown by status so tampering is visible)."""
    return _attestation_rows(state, task_id)[1]


def current_state(state: Path, root: Path, task: dict[str, Any], policy: dict[str, Any], seen: dict[str, Any] | None = None) -> dict[str, Any]:
    """The only function that answers 'is this task verified right now?'. Re-derives freshness from the live workspace."""
    rec = load_verification(state, task["id"])
    if not rec:
        return {"status": "not_verified", "fresh": False, "reasons": ["no verification has been run"], "record": None}
    reasons = []
    body = {k: v for k, v in rec.items() if k not in ("record_sha", "hmac")}
    h = _safe_sha(body)
    if h is None or h != rec.get("record_sha"):
        reasons.append("verification record does not match its own hash")
    if _key() and not _same(rec.get("hmac", ""), _sign(body) or ""):
        reasons.append("verification record signature is invalid")
    if _sealed(task["id"], "verification", rec.get("record_sha", "")) is False:
        reasons.append("verification record is not in the external seal log")
    probs = contract_problems(state, task)
    reasons += ["contract: " + p for p in probs]
    c = latest_contract(state, task["id"])
    if c and rec.get("contract_sha") != c.get("contract_sha"):
        reasons.append("verification was made against an older contract")
    art, scope, unbound = bound_artifacts(root, c, seen)
    if unbound:
        reasons.append(unbound)
    elif scope == "workspace" and rec.get("binding_scope") != "workspace":
        reasons.append("this verification predates content binding for tasks without declared deliverables; run `taskrail verify` again")
    elif sha(art) != rec.get("artifacts_digest"):
        reasons.append("deliverables changed since verification" if scope == "deliverables" else
                       "files in the workspace changed since verification (no deliverables are declared, so the whole workspace is bound)")
    if rec.get("foreign_changes"):  # taskrail/writers.py: another task's worker changed these files, so this result is not this task's
        reasons.append(str(rec["foreign_changes"]))
    if rec.get("policy_sha") != policy_sha(policy):
        reasons.append("verification policy changed since verification")
    if reasons:
        return {"status": "inconclusive", "fresh": False, "reasons": reasons, "record": rec, "was": rec.get("status")}
    # attestations may have arrived since the deterministic run: re-evaluate them against the live contract
    if c:
        sc = load_stop_claim(state, task["id"])
        if (rec.get("stop") or {}).get("claim_sha") != (sc or {}).get("claim_sha"):
            return {"status": "inconclusive", "fresh": False, "reasons": ["stop claim changed since verification"], "record": rec, "was": rec.get("status")}
        stop = {"claim": sc, "check_status": (rec.get("stop") or {}).get("check_status")} if sc else None
        again = evaluate(c, [{"name": r["name"], "status": r["status"], "reason": r.get("reason")} for r in rec.get("checks", [])], art, attestations(state, task["id"]), [], policy, stop, (scope, None))
        return {"status": again["status"], "fresh": True, "reasons": again["reasons"], "record": rec, "level_required": again["level_required"]}
    return {"status": rec.get("status"), "fresh": True, "reasons": [], "record": rec}


def binding(state: Path, root: Path, task: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    """What an approval covers, recomputed from the LIVE workspace (never copied from a stored record)."""
    st = current_state(state, root, task, policy)
    rec = st.get("record") or {}
    c = latest_contract(state, task["id"]) or {}
    art, scope, _ = bound_artifacts(root, c)
    return {"contract_sha": c.get("contract_sha"), "record_sha": rec.get("record_sha"), "policy_sha": policy_sha(policy),
            "artifacts_digest": sha(art), "binding_scope": scope, "verification_status": st["status"], "fresh": st["fresh"]}


# ---------------------------------------------------------------- approval
def _apath(state: Path, task_id: str) -> Path:
    return state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.approval.json"


def _abody(rec: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in rec.items() if k not in ("approval_sha", "hmac")}


def record_approval(state: Path, root: Path, task: dict[str, Any], policy: dict[str, Any], by: str, note: str, accepted_unverified: bool,
                    expected_id: str | None = None) -> dict[str, Any]:
    """Record a human approval of the task's CURRENT state as an authority record: hashed, signed with the key when one
    is configured, and appended to the seal log. The caller decides whether approving is allowed; this only records.
    expected_id: the task the person named; nothing is signed for another one."""
    from . import boundary
    tid = check_task_id(task["id"])
    if expected_id is not None and tid != expected_id:
        raise SystemExit(f"Nothing was approved: the approval is for task {expected_id}, but the task that was read is {tid}.")
    rec = {"schema": APPROVAL_SCHEMA, "task_id": tid, "status": "approved", "required_before_shared_state": True,
           "approved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "approved_by": by, "note": note,
           "accepted_unverified": bool(accepted_unverified), "binding": binding(state, root, task, policy),
           "trust": trust_level(), "made_in": boundary.context() or "direct", "nonce": os.urandom(8).hex()}
    rec["verification_status"] = rec["binding"]["verification_status"]
    rec["approval_sha"] = sha(_abody(rec))
    sig = _sign(_abody(rec))
    if sig:
        rec["hmac"] = sig
    _atomic_write(_apath(state, tid), rec)
    _seal(tid, "approval", rec["approval_sha"])
    return rec


def load_approval(state: Path, task_id: str) -> dict[str, Any] | None:
    return _read(_apath(state, task_id))


def withdraw_approval(state: Path, task_id: str, status: str, by: str, note: str) -> dict[str, Any]:
    """A human rejected the work or asked for a revision: the standing approval (if any) stops counting. With a seal
    directory the withdrawal is sealed too, so restoring the old approval file does not bring the approval back."""
    tid = check_task_id(task_id)
    old = load_approval(state, tid) or {}
    if old.get("approval_sha"):
        _seal(tid, "approval-withdrawn", old["approval_sha"])
    rec = {"schema": APPROVAL_SCHEMA, "task_id": tid, "status": status, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "by": by, "note": note, "withdraws": old.get("approval_sha")}
    _atomic_write(_apath(state, tid), rec)
    return rec


def approval_problems(state: Path, root: Path, task: dict[str, Any] | None, approval: dict[str, Any] | None, policy: dict[str, Any]) -> list[str]:
    """Why the task may NOT be treated as approved right now (empty list = a valid approval covers the current work).

    Fails closed: no task, no approval record, a record for another task, a record that fails its hash, signature or seal,
    a withdrawn approval, any change to the contract, verification, policy or bound files since approval, and work that
    is no longer verified (unless the signed record says a human accepted it unverified) are all problems.
    `approval` (the copy kept in the proof packet or task file) is used only to word the message for approvals made
    before approval records existed; the decision is taken from the record."""
    if not task or not valid_task_id(task.get("id")):
        return ["the task this approval names does not exist"]
    tid = task["id"]
    rec = load_approval(state, tid)
    if not rec:
        if (approval or {}).get("status") == "approved":
            return ["this approval was recorded by an older TaskRail that did not sign approvals; review and run `taskrail approve` again"]
        return ["no approval is recorded for this task"]
    if rec.get("status") != "approved":
        return [f"the approval was withdrawn ({rec.get('status')})"]
    out = []
    if rec.get("task_id") != tid:
        out.append("the approval record names a different task")
    h = _safe_sha(_abody(rec))
    if h is None or h != rec.get("approval_sha"):
        out.append("the approval record does not match its own hash (edited after approval)")
    if _key() and not _same(rec.get("hmac", ""), _sign(_abody(rec)) or ""):
        out.append("the approval is not signed with the configured signing key (it was not made by a key holder)")
    if seal_dir():
        if not _sealed(tid, "approval", rec.get("approval_sha", "")):
            out.append("the approval is not in the external seal log")
        elif _sealed(tid, "approval-withdrawn", rec.get("approval_sha", "")):
            out.append("the approval was withdrawn (rejected or sent back for revision)")
    if out:
        return out  # not authentic: nothing else in the record is worth comparing
    b = rec.get("binding") or {}
    now = binding(state, root, task, policy)
    names = {"contract_sha": "the contract", "artifacts_digest": "the bound files", "policy_sha": "the proof policy", "record_sha": "the verification record"}
    for k, what in names.items():
        if not b.get(k) and k != "record_sha":
            out.append(f"the approval does not say which state of {what} it covers")
        elif b.get(k) != now.get(k):
            out.append(f"{what} changed since approval")
    if now.get("binding_scope") == "unbound":
        out.append("nothing binds this approval to file contents (no deliverables declared and the workspace could not be bound as a whole)")
    if rec.get("accepted_unverified") is not True and (now["verification_status"] != "verified" or not now["fresh"]):
        out.append(f"the work is not verified now ({now['verification_status']}{'' if now['fresh'] else ', stale'}) and the approval does not accept unverified work")
    return out


def _has_file(p: Path) -> bool:
    return p.is_file() or (p.is_dir() and any(q.is_file() for q in p.rglob("*")))


def _inside(p: Path, top: Path) -> bool:
    return p == top or top in p.parents


def _really_listed(p: Path) -> bool:
    """The name is a directory entry. Windows also opens names that are not (`a.txt:stream`, `a.txt.`), and a digest does not cover those."""
    try:
        return os.path.normcase(p.name) in {os.path.normcase(n) for n in os.listdir(p.parent)}
    except OSError:
        return False


def publication_problems(state: Path, root: Path, task: dict[str, Any], files: list[str]) -> list[str]:
    """What stops this work from being published or submitted, beyond approval_problems (which decides whether the approval is genuine and
    still matches the files). Each entry is a sentence with the next step. `files`: the paths about to be published; empty means the
    declared deliverables."""
    out = []
    tid = task["id"]
    rec = load_approval(state, tid) or {}
    again = "review the work, then run `taskrail proof --check-acceptance` and `taskrail approve` again"
    if not _key():
        out.append("No signing key is configured here, so this approval cannot be authenticated. Set TASKRAIL_SEAL_KEY_FILE to your key file"
                   + ("." if rec.get("hmac") else f"; the approval itself is unsigned, so with the key set, {again}."))
    elif rec.get("status") == "approved" and not rec.get("hmac"):
        out.append(f"This approval is unsigned: it was made without the signing key. With the key set, {again}.")
    # a reject or revise also marks the task file, so an old approval record put back alone does not revive the approval
    withdrawn = (task.get("approval") or {}).get("status")
    if rec.get("status") == "approved" and withdrawn in ("rejected", "revision_requested"):
        out.append(f"The task is marked {withdrawn}, so its earlier approval does not count. To publish, {again}.")
    contract = latest_contract(state, tid) or {}
    declared = [str(d) for d in contract.get("deliverables") or []]
    if not declared:
        out.append("No deliverables are declared, so nothing states which files were approved for publication. Create the task with "
                   "`taskrail new ... --deliverable PATH` (or add the paths to \"deliverables\" in its task file and run `taskrail contract freeze`), "
                   "then run proof and approve.")
        return out
    base = root.resolve()
    now = deliverable_digests(root, declared)
    missing = [d for d in declared if now[d] is None or not _has_file(base / d)]
    if missing:
        out.append(f"Declared deliverable missing, empty or outside the workspace: {', '.join(missing)}. Restore it, or {again}.")
    verified = load_verification(state, tid) or {}
    if (rec.get("binding") or {}).get("record_sha") == verified.get("record_sha"):
        was = verified.get("artifacts") or {}
        changed = [d for d in declared if d not in missing and d in was and was[d] != now[d]]
        if changed:
            out.append(f"Changed since it was verified (edited, or a file was added or removed): {', '.join(changed)}. Undo the change, or {again}.")
    tops = [Path(os.path.normpath(base / d)) for d in declared]
    refused = []
    for f in files:
        p = Path(os.path.normpath(base / f))
        # both the path as written and what it leads to must lie in a declared deliverable; a link elsewhere is not an approved file
        if not (_really_listed(p) and _has_file(p) and any(_inside(p, t) and _inside(p.resolve(), t.resolve()) for t in tops)):
            refused.append(f)
    if refused:
        out.append(f"Not in the approved set: {', '.join(refused)}. Approved: {', '.join(declared)}. Leave it out, or declare it with --deliverable, "
                   "then verify and approve again.")
    return out


def escalation(task: dict[str, Any], st: dict[str, Any], action: str | None = None) -> dict[str, Any]:
    """Who must act next. Pure policy: no model call. L4 (human) is the only way to authorise a consequential action."""
    cfg = task_view(task)["verification"]
    consequential = cfg["consequential"] or (action is not None and action in cfg["human_required_for"])
    s = st["status"]
    # "action" uses the vocabulary of taskrail.interrupts.ACTIONS so the existing allocator picks the reviewer, model and budget
    if s == "failed":
        return {"next": "correct", "who": "worker", "action": "continue", "why": "verification failed; bounded correction or stop"}
    if s == "stopped":
        return {"next": "resolve", "who": "human", "action": "ask_human", "why": "the worker stopped correctly; the objective is NOT met. Supply what was missing (authorization, resolved conflict, decision) in a new contract version, or close the task"}
    if s != "verified":
        lv = cfg["level"]
        pending = [r for r in st.get("reasons", []) if r[:2] in ("L2", "L3", "L4")]
        if pending:
            who = "independent reviewer" if lv in ("L2", "L3") else "human"
            return {"next": "assess", "who": who, "action": "independent_review" if lv in ("L2", "L3") else "ask_human", "why": pending[0]}
        return {"next": "decide", "who": "human", "action": "ask_human", "why": "; ".join(st.get("reasons", [])[:2]) or "insufficient evidence"}
    if consequential:
        return {"next": "approve", "who": "human", "action": "ask_human", "why": "verified, but the action is consequential; automatic acceptance never authorises it"}
    return {"next": "accept", "who": "none", "action": "continue", "why": "verified deterministically within policy"}
