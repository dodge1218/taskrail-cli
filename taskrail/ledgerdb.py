"""PROTOTYPE: SQLite authoritative spend ledger (not wired into the router; see docs/research/LEDGER_SQLITE.md).

What SQLite adds over the shared JSONL protocol (ledgerio.py):
  - reserve() is one BEGIN IMMEDIATE transaction: read outstanding spend, compare with the limit and
    insert the reservation atomically, so two processes can never both pass the same budget check.
    With JSONL the check and the append are separate steps, so concurrent callers can oversubscribe.
  - Torn or interleaved rows cannot happen (the engine owns the file), and settle/expire are updates.
  - Import is idempotent and lossless: every JSONL line is kept verbatim (raw TEXT, unique by source+line number);
    malformed lines go to `quarantine`, never dropped.
Life of a reservation (rows are only ever added, never changed):
  reservation -> settle, by its owner with measured use: final. The unused part is free again.
  reservation -> settle by settle_unknown() or reconcile(): OPEN. Unknown use stays charged at the whole reservation, marked
    usage=unknown; a later measurement adds one `correction` row with the difference, so nothing is charged or released twice.
  A reservation names its owner process (pid + start time + machine) and attach() adds the worker's process. reconcile() touches
  an unsettled reservation only when all of these have certainly ended.
Stdlib only. Needs a local filesystem (WAL does not work on network shares or synced folders).
"""
from __future__ import annotations

import contextlib, functools, hashlib, json, os, pathlib, platform, sqlite3, time, uuid

from . import proctree

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT, kind TEXT, ts TEXT, date TEXT, account TEXT, model TEXT,
  label TEXT, tin INTEGER, cached INTEGER, tout INTEGER, usd REAL, extra TEXT, raw TEXT,
  line_sha TEXT, source TEXT, line_no INTEGER, UNIQUE(source, line_no));
CREATE INDEX IF NOT EXISTS ev_acct ON events(account, date);
CREATE INDEX IF NOT EXISTS ev_rid ON events(rid);
CREATE TABLE IF NOT EXISTS quarantine(
  seq INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, line_no INTEGER, sha256 TEXT, text TEXT, UNIQUE(source, line_no));
"""
KNOWN = {"rid", "id", "kind", "ts", "date", "account", "model", "label", "in", "cached", "out", "usd"}


def connect(path):
    db = sqlite3.connect(str(path), timeout=10, isolation_level=None)  # autocommit; we issue BEGIN ourselves
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA busy_timeout=10000")
    db.executescript(SCHEMA)
    return db


def outstanding(db, account):
    """Recorded spend: settled/legacy rows count their usd; a reservation counts until its settle exists."""
    return db.execute("""
        SELECT COALESCE(SUM(usd), 0) FROM events e WHERE account = ? AND NOT (
          kind = 'reservation' AND EXISTS (SELECT 1 FROM events s WHERE s.rid = e.rid AND s.kind = 'settle'))""",
                      (account,)).fetchone()[0]


class AtLeast(int):
    """A reading that is not final: the use so far. It can raise a charge, never lower one."""


def _amount(usd):
    """A negative or undefined amount would give budget back, so it is refused; a reservation then stays held."""
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not 0 <= usd < float("inf"):
        raise ValueError(f"not a possible amount: {usd!r}")


@functools.lru_cache(maxsize=1)
def _where():
    """This machine and process-number space, as a short hash (no host name in the ledger). Process numbers mean nothing elsewhere."""
    try:
        ns = os.readlink("/proc/self/ns/pid")
    except OSError:
        ns = ""
    return hashlib.sha256(f"{platform.node()}|{ns}".encode("utf-8", "replace")).hexdigest()[:12]


def owner(pid=None):
    """Identity of a process, to be stored with a reservation."""
    pid = pid or os.getpid()
    return {"pid": pid, "started": proctree.started(pid), "where": _where()}


def owner_gone(o):
    """True only if this owner has certainly ended (a process on another machine cannot be judged from here)."""
    try:
        return o["where"] == _where() and proctree.gone(int(o["pid"]), o.get("started"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def reserve(db, account, worst_usd, limit_usd, model="", label="", now=None, owned=True):
    """Atomically reserve worst_usd against limit_usd. Returns the reservation id or raises OverflowError.
    The calling process is recorded as the owner; owned=False is for a reservation that outlives the process that makes it."""
    _amount(worst_usd)
    extra = json.dumps({"owner": owner()}) if owned else None
    db.execute("BEGIN IMMEDIATE")
    try:
        spent = outstanding(db, account)
        if spent + worst_usd > limit_usd:
            raise OverflowError(f"{account}: ${spent:.4f} spent/reserved + ${worst_usd:.4f} exceeds ${limit_usd:.2f}")
        rid = uuid.uuid4().hex
        t = now or time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        db.execute("INSERT INTO events(rid,kind,ts,date,account,model,label,usd,extra,line_sha,source) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (rid, "reservation", t, t[:10], account, model, label, worst_usd, extra, None, "live"))
        db.execute("COMMIT")
        return rid
    except BaseException:
        db.execute("ROLLBACK")
        raise


@contextlib.contextmanager
def _transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


def _reservation(db, rid):
    r = db.execute("SELECT account, model, label, usd FROM events WHERE rid=? AND kind='reservation'", (rid,)).fetchone()
    if r is None:
        raise KeyError(f"no reservation {rid}")
    return r


def _booked(db, rid):
    """(amount booked, details of the last row) of a settled reservation, or None while it is unsettled."""
    rows = db.execute("SELECT usd, extra FROM events WHERE rid=? AND kind IN ('settle', 'correction') ORDER BY seq", (rid,)).fetchall()
    return (sum(r[0] or 0 for r in rows), json.loads(rows[-1][1] or "{}")) if rows else None


def _add(db, rid, res, kind, usd, extra, tin=0, cached=0, tout=0):
    t = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    extra = {k: v for k, v in extra.items() if v is not None}
    db.execute("INSERT INTO events(rid,kind,ts,date,account,model,label,tin,cached,tout,usd,extra,line_sha,source) "
               "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (rid, kind, t, t[:10], *res[:3], tin, cached, tout, usd, json.dumps(extra) if extra else None, None, "live"))


def attach(db, rid, pid):
    """Record the worker process of a reservation: while it may still run, reconcile() leaves the reservation alone."""
    with _transaction(db):
        _add(db, rid, _reservation(db, rid), "worker", None, {"owner": owner(pid)})


def settle(db, rid, usd, tin=0, cached=0, tout=0, error=None):
    """Book the measured use; final. After an estimate or a reconcile it adds the difference; a second final settle is refused."""
    _amount(usd)
    with _transaction(db):
        res, was = _reservation(db, rid), _booked(db, rid)
        if was is None:
            _add(db, rid, res, "settle", usd, {"error": error}, tin, cached, tout)
        elif was[1].get("open"):
            _add(db, rid, res, "correction", usd - was[0], {"error": error}, tin, cached, tout)
        else:
            raise ValueError(f"reservation {rid} already settled")


def settle_unknown(db, rid, error=None, at_least=0):
    """The use cannot be read: charge the whole reservation, or `at_least` (use already seen) if that is more, marked as an estimate. Changes nothing if it is settled already. Returns the booked amount."""
    _amount(at_least)
    with _transaction(db):
        res, was = _reservation(db, rid), _booked(db, rid)
        if was is not None:
            return was[0]
        charge = max(res[3], at_least)
        _add(db, rid, res, "settle", charge, {"error": error, "usage": "unknown", "open": True})
        return charge


def _ended(db, rid, ownerless):
    """(every process of this reservation has certainly ended; its worker is known and has ended, so its use can be read; processes seen).
    A controller that died before it could record its worker may have left one running unseen, so no reading is complete then."""
    rows = [(k, json.loads(x or "{}").get("owner")) for k, x in
            db.execute("SELECT kind, extra FROM events WHERE rid=? AND kind IN ('reservation', 'worker')", (rid,)).fetchall()]
    owners, workers = [o for _, o in rows if o], [o for k, o in rows if k == "worker"]
    if not owners:
        return ownerless, ownerless, 0
    return all(map(owner_gone, owners)), bool(workers) and all(map(owner_gone, workers)), len(rows)


def reconcile(db, account, usage=None, ownerless=False):
    """Settle the reservations whose processes have all certainly ended. Safe to repeat and to run in several processes at once.

    usage(reservation dict: rid, label, ts, reserved) returns the final use; None, 0, AtLeast or an error means unknown, which stays charged
    in full. An open settlement is corrected when a measurement is available now: an estimate to the measured use, an earlier
    measurement only upwards (records may still have been arriving). A charge is never lowered while the worker may still run. ownerless=True also settles reservations that name no process;
    use it only when the run they belong to is known to be over. Returns the changes made."""
    done = []
    rows = db.execute("SELECT rid, label, ts, usd, extra FROM events WHERE account=? AND kind='reservation' AND rid IS NOT NULL ORDER BY seq", (account,)).fetchall()
    for rid, label, ts, reserved, extra in rows:
        was, before = _booked(db, rid), _ended(db, rid, ownerless)
        if not (before[0] if was is None else was[1].get("open")):
            continue
        try:
            used = usage({"rid": rid, "label": label, "ts": ts, "reserved": reserved}) if usage else None
            _amount(used)
        except Exception:  # noqa: BLE001  (unreadable, whatever the reason)
            used = None
        used = used or 0  # work was admitted and its process is gone: a reading of 0 means that no record was found
        with _transaction(db):  # look again: the owner or another reconcile may have settled it meanwhile
            res, was = _reservation(db, rid), _booked(db, rid)
            after = _ended(db, rid, ownerless)  # the reading counts only if the same worker had ended before it and is still the only one
            measured = bool(used and before[1] and after == before and not isinstance(used, AtLeast))
            how = {"reconciled": True, "open": True, "usage": None if measured else "unknown"}
            if was is None:
                if not after[0]:
                    continue
                now = used if measured else max(reserved, used)
                _add(db, rid, res, "settle", now, {"error": "owner ended without settling", **how})
            elif was[1].get("open") and (used > was[0] or measured and was[1].get("usage") == "unknown"):
                now = used
                _add(db, rid, res, "correction", now - was[0], how)
            else:
                continue
        done.append({"rid": rid, "label": label, "reserved": reserved, "was": was and was[0], "booked": now, "estimated": not measured})
    return done


def sessions(db, account):
    """Every reservation with what is booked for it now (None: still held). owned is False for one that names no process, as in older versions."""
    out = []
    for rid, label, extra in db.execute("SELECT rid, label, extra FROM events WHERE account=? AND kind='reservation' ORDER BY seq", (account,)).fetchall():
        b = _booked(db, rid)
        out.append({"rid": rid, "label": label, "booked": b and b[0], "estimated": bool(b) and b[1].get("usage") == "unknown", "owned": bool(json.loads(extra or "{}").get("owner"))})
    return out


def summary(db, account):
    """{"measured", "estimated", "reserved"}: booked from measurements, booked as whole reservations because the use is unknown, still held."""
    out = {"measured": 0, "estimated": 0, "reserved": 0}
    for rid, usd in db.execute("SELECT rid, usd FROM events WHERE account=? AND kind='reservation'", (account,)).fetchall():
        b = _booked(db, rid)
        out["reserved" if b is None else "estimated" if b[1].get("usage") == "unknown" else "measured"] += usd if b is None else b[0]
    return out


def import_jsonl(db, jsonl_path, source=None):
    """Idempotent, lossless import. Opens the JSONL read-only. Returns (imported, skipped_duplicates, malformed)."""
    p = pathlib.Path(jsonl_path)
    text = p.read_bytes().decode("utf-8", "replace")
    lines = text.split("\n")
    lines.pop()  # a trailing partial line (no newline) is an in-flight write; the next import picks it up
    src = source or p.name
    n = dup = bad = 0
    db.execute("BEGIN IMMEDIATE")
    try:
        for i, line in enumerate(lines, 1):
            s = line.strip()
            if not s:
                continue
            sha = hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()
            try:
                r = json.loads(s)
                if not isinstance(r, dict):
                    raise ValueError
            except ValueError:
                bad += db.execute("INSERT OR IGNORE INTO quarantine(source,line_no,sha256,text) VALUES(?,?,?,?)",
                                  (src, i, sha, s)).rowcount
                continue
            extra = {k: v for k, v in r.items() if k not in KNOWN}
            cur = db.execute(
                "INSERT OR IGNORE INTO events(rid,kind,ts,date,account,model,label,tin,cached,tout,usd,extra,raw,line_sha,source,line_no) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (r.get("id"), r.get("kind", "legacy"), r.get("ts"), r.get("date"), r.get("account", "free"), r.get("model"),
                 r.get("label"), r.get("in"), r.get("cached"), r.get("out"), r.get("usd"),
                 json.dumps(extra) if extra else None, s, sha, src, i))
            if cur.rowcount:
                n += 1
            else:
                dup += 1
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise
    return n, dup, bad
