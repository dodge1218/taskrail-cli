"""Spend-ledger I/O shared by every writer and reader (stdlib only).

The canonical copy lives in taskrail/ledgerio.py. Other projects vendor it byte-for-byte
(tests/test_ledgerio.py checks the hashes), so every process follows ONE protocol:

  Writers  take an exclusive lock on "<ledger>.lock" (msvcrt byte lock on Windows, fcntl.flock
           elsewhere) and append ONE complete newline-terminated line with a single write in
           append mode (see _open_append). If the lock cannot be had within 10s the row is written anyway: a spend row is
           never dropped for lack of a lock.
  Readers  are lock-free. A last line with no trailing newline is an in-flight write and is ignored.
           Any other line that is not a JSON object is MALFORMED. It is never skipped silently:
             - the raw text is preserved in "<ledger>.quarantine.jsonl" (deduplicated by sha256),
             - the ledger is flagged in "<ledger>.unreliable", and
             - paid calls are blocked (see require_reliable) until an owner runs `accept`
               with a note and a conservative haircut, which is recorded in "<ledger>.audit.jsonl".
           Free workloads are not blocked.
The ledger file itself is never rewritten by this module.

CLI:  python ledgerio.py status LEDGER
      python ledgerio.py accept LEDGER --note "why" --haircut-usd 1.50
"""
from __future__ import annotations

import argparse, contextlib, datetime, hashlib, json, os, pathlib, sys, time

PROTOCOL = 1


class LedgerUnreliable(RuntimeError):
    """The ledger holds unreviewed malformed records: a paid call cannot be budgeted safely."""


@contextlib.contextmanager
def file_lock(path, timeout=10.0):
    """Exclusive cross-process lock on '<path>.lock'. Yields True if held, False on timeout."""
    p = pathlib.Path(str(path) + ".lock")
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(p, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    held, deadline = False, time.monotonic() + timeout
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                held = True
                break
            except OSError:
                if time.monotonic() > deadline:
                    break
                time.sleep(0.003)
        yield held
    finally:
        if held:
            try:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, 0)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def _open_append(path):
    """A file descriptor whose writes always go to the end of the file, as one step. On Windows os.O_APPEND is "seek to the end, then write":
    two processes without the lock overwrite each other. A handle with append-only access has no such gap."""
    if os.name != "nt":
        return os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    import ctypes, msvcrt
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    # FILE_READ_DATA | FILE_APPEND_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE, shared for reading and writing, OPEN_ALWAYS
    h = k.CreateFileW(os.path.abspath(path), 0x1 | 0x4 | 0x80 | 0x100000, 0x1 | 0x2, None, 4, 0x80, None)
    if h is None or h == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(h, os.O_RDWR | os.O_BINARY | os.O_NOINHERIT)
    except OSError:
        k.CloseHandle(h)
        raise


def _write_all(fd, data):
    """os.write may write less than asked (a full disk, a quota). A row that is not completely on disk is an error, never a success."""
    while data:
        n = os.write(fd, data)
        if n <= 0:
            raise OSError("ledger write made no progress")
        data = data[n:]


def append_line(path, text, precheck=None):
    """Append one complete line under the shared lock (protocol v1).

    precheck: optional callable run INSIDE the lock, immediately before the write; if it raises, nothing is
    written. This makes "check the cap" and "reserve the spend" one atomic step across processes. If the lock
    cannot be had, a plain spend row is still written (never dropped), but a precheck-guarded write fails closed
    (OverflowError) because the cap could not be checked safely.
    If the file ends without a newline (a crashed or short earlier write), a newline is written first so the
    fragment becomes its own malformed line (quarantined, ledger flagged) instead of corrupting this row."""
    if "\n" in text or "\r" in text:
        raise ValueError("a ledger row must be a single line")
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (text + "\n").encode("utf-8")
    with file_lock(path) as held:
        if precheck is not None:
            if not held:
                raise OverflowError("ledger busy: could not take the ledger lock to check the cap safely; retry")
        fd = _open_append(path)
        try:
            size = os.fstat(fd).st_size
            if size:
                os.lseek(fd, size - 1, 0)
                if os.read(fd, 1) != b"\n":
                    if held:  # end the fragment first: no writer is active, so it is torn, and precheck must see (and refuse on) it
                        _write_all(fd, b"\n")
                    else:
                        data = b"\n" + data
            if precheck is not None:
                precheck()
            _write_all(fd, data)
        finally:
            os.close(fd)


def _sha(text):
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _flag_path(path):
    return pathlib.Path(str(path) + ".unreliable")


def read_ledger(path, record=True):
    """Return (rows, malformed). malformed = [{'line', 'sha256', 'text'}]. With record=True any
    malformed line is quarantined and the ledger flagged before returning."""
    path = pathlib.Path(path)
    if not path.exists():
        return [], []
    raw = path.read_bytes().decode("utf-8", errors="replace")
    lines = raw.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    elif lines:
        lines.pop()  # no trailing newline: another process is mid-write
    rows, bad = [], []
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if not s:
            continue
        try:
            r = json.loads(s)
        except (ValueError, RecursionError):  # also a number too long to parse, or absurd nesting
            r = None
        if isinstance(r, dict) and not _bad_amounts(r):
            rows.append(r)
        else:
            bad.append({"line": i, "sha256": _sha(s), "text": s})
    if bad and record:
        record_malformed(path, bad)
    return rows, bad


AMOUNT_FIELDS = ("usd", "in", "out", "cached", "cache_write", "requests", "web_searches")


def _bad_amounts(row):
    """Names of spend fields whose value cannot be true: negative, not finite, absurdly large, or not a number. Such a row is treated
    like a torn line (quarantined, ledger flagged): summing it would let one written row give budget back."""
    out = []
    for k in AMOUNT_FIELDS:
        v = row.get(k)
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v in (float("inf"), float("-inf")) or v < 0 or v > 1e15:
            out.append(k)
    return out


def record_malformed(path, bad):
    path = pathlib.Path(path)
    q = pathlib.Path(str(path) + ".quarantine.jsonl")
    flag = _flag_path(path)
    with file_lock(flag):
        seen = set()
        if q.exists():
            for line in q.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    seen.add(json.loads(line).get("sha256"))
                except (json.JSONDecodeError, AttributeError):
                    pass
        for b in bad:
            if b["sha256"] not in seen:
                append_line(q, json.dumps({"ledger": path.name, "line": b["line"], "sha256": b["sha256"],
                                           "first_seen": _now(), "text": b["text"]}))
                seen.add(b["sha256"])
        state = json.loads(flag.read_text(encoding="utf-8")) if flag.exists() else {
            "ledger": path.name, "protocol": PROTOCOL, "since": _now(), "malformed": [], "accepted": None}
        known = {m["sha256"] for m in state["malformed"]}
        for b in bad:
            if b["sha256"] not in known:
                state["malformed"].append({"line": b["line"], "sha256": b["sha256"]})
        tmp = pathlib.Path(str(flag) + ".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, flag)


def status(path):
    """{'flagged', 'blocking', 'haircut_usd', 'unreviewed', 'malformed'} from the flag file."""
    flag = _flag_path(path)
    if not flag.exists():
        return {"flagged": False, "blocking": False, "haircut_usd": 0.0, "unreviewed": [], "malformed": 0}
    st = json.loads(flag.read_text(encoding="utf-8"))
    acc = st.get("accepted") or {}
    covered = set(acc.get("covers", []))
    unreviewed = [m for m in st["malformed"] if m["sha256"] not in covered]
    return {"flagged": True, "blocking": bool(unreviewed), "haircut_usd": float(acc.get("haircut_usd") or 0.0),
            "unreviewed": unreviewed, "malformed": len(st["malformed"])}


def require_reliable(path, free=False):
    """Call before any paid call. Re-reads the ledger (so a fresh tear is caught), then returns the
    conservative haircut (USD) to add to recorded spend, or raises LedgerUnreliable.
    Verified-free workloads (free=True) are never blocked."""
    read_ledger(path)
    st = status(path)
    if free:
        return 0.0
    if st["blocking"]:
        lines = ", ".join(str(m["line"]) for m in st["unreviewed"][:5])
        raise LedgerUnreliable(
            f"ledger {pathlib.Path(path).name} has {len(st['unreviewed'])} unreviewed malformed record(s) "
            f"(line {lines}); remaining budget cannot be established. Preserved in "
            f"{pathlib.Path(path).name}.quarantine.jsonl. Review, then: python ledgerio.py accept <ledger> "
            f"--note ... --haircut-usd N")
    return st["haircut_usd"]


def accept(path, note, haircut_usd):
    if not note or not note.strip():
        raise ValueError("accept needs a note recording how the malformed records were assessed")
    flag = _flag_path(path)
    with file_lock(flag):
        state = json.loads(flag.read_text(encoding="utf-8"))
        state["accepted"] = {"ts": _now(), "note": note, "haircut_usd": float(haircut_usd),
                             "covers": [m["sha256"] for m in state["malformed"]]}
        tmp = pathlib.Path(str(flag) + ".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, flag)
    append_line(str(path) + ".audit.jsonl", json.dumps({"ts": _now(), "event": "accept", "note": note,
                                                         "haircut_usd": float(haircut_usd),
                                                         "covers": len(state["malformed"])}))


def _main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["status", "accept"])
    ap.add_argument("ledger")
    ap.add_argument("--note")
    ap.add_argument("--haircut-usd", type=float, default=0.0)
    a = ap.parse_args(argv)
    if a.cmd == "status":
        rows, bad = read_ledger(a.ledger)
        print(json.dumps({"rows": len(rows), "malformed_now": len(bad), **status(a.ledger)}, indent=2, default=str))
        return 0
    accept(a.ledger, a.note, a.haircut_usd)
    print("accepted; recorded in", str(a.ledger) + ".audit.jsonl")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
