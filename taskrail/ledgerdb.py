"""PROTOTYPE: SQLite authoritative spend ledger (not wired into the router; see docs/research/LEDGER_SQLITE.md).

What SQLite adds over the shared JSONL protocol (ledgerio.py):
  - reserve() is one BEGIN IMMEDIATE transaction: read outstanding spend, compare with the limit and
    insert the reservation atomically, so two processes can never both pass the same budget check.
    With JSONL the check and the append are separate steps, so concurrent callers can oversubscribe.
  - Torn or interleaved rows cannot happen (the engine owns the file), and settle/expire are updates.
  - Import is idempotent and lossless: every JSONL line is kept verbatim (raw TEXT, unique by source+line number);
    malformed lines go to `quarantine`, never dropped.
Stdlib only. Needs a local filesystem (WAL does not work on network shares or synced folders).
"""
from __future__ import annotations

import hashlib, json, pathlib, sqlite3, time, uuid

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


def reserve(db, account, worst_usd, limit_usd, model="", label="", now=None):
    """Atomically reserve worst_usd against limit_usd. Returns the reservation id or raises OverflowError."""
    db.execute("BEGIN IMMEDIATE")
    try:
        spent = outstanding(db, account)
        if spent + worst_usd > limit_usd:
            raise OverflowError(f"{account}: ${spent:.4f} spent/reserved + ${worst_usd:.4f} exceeds ${limit_usd:.2f}")
        rid = uuid.uuid4().hex
        t = now or time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        db.execute("INSERT INTO events(rid,kind,ts,date,account,model,label,usd,line_sha,source) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (rid, "reservation", t, t[:10], account, model, label, worst_usd, None, "live"))
        db.execute("COMMIT")
        return rid
    except BaseException:
        db.execute("ROLLBACK")
        raise


def settle(db, rid, usd, tin=0, cached=0, tout=0, error=None):
    db.execute("BEGIN IMMEDIATE")
    try:
        r = db.execute("SELECT account, model, label, ts FROM events WHERE rid=? AND kind='reservation'", (rid,)).fetchone()
        if r is None:
            raise KeyError(f"no reservation {rid}")
        if db.execute("SELECT 1 FROM events WHERE rid=? AND kind='settle'", (rid,)).fetchone():
            raise ValueError(f"reservation {rid} already settled")
        t = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
        db.execute("INSERT INTO events(rid,kind,ts,date,account,model,label,tin,cached,tout,usd,extra,line_sha,source) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (rid, "settle", t, t[:10], r[0], r[1], r[2], tin, cached, tout, usd,
                    json.dumps({"error": error}) if error else None, None, "live"))
        db.execute("COMMIT")
    except BaseException:
        db.execute("ROLLBACK")
        raise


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
