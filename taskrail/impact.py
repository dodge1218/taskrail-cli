"""Local resource and savings accounting, statistics and optional reporting. Standard library only; no model calls.

Everything lives under ~/.taskrail/impact/ (TASKRAIL_IMPACT_HOME overrides):
  receipts.jsonl   append-only. One line per economic receipt revision. Identity = receipt_id (stable across re-imports,
                   machines, report cadences and upgrades); the newest revision of an id wins; kind "withdraw" removes it.
  config.json      installation id, consent mode (default "private"), optional reporter id + secret, endpoint (default none),
                   baseline settings. Written atomically.
  submitted.json   receipt_id -> content hash last included in a report, so nothing is reported twice.
  outbox/          built reports. With no endpoint configured they stay here (status "queued"); nothing is transmitted.

Receipt kinds:
  usage    resource consumption of one model call (from TaskRail ledgers). No savings by itself.
  saving   a net saving against a stated baseline: net = baseline_usd - actual_usd - overhead_usd (overhead counted once,
           here, and never inside actual_usd). Classes: verified (matched comparison with deterministic acceptance),
           estimated (a configured baseline ratio), manual (self-reported; never verified).
  withdraw marks a receipt id removed (correction or deletion); history is kept.

Money kinds are never mixed: actual (cash billed), modeled (API list-price equivalent), subscription (quota, no cash).
"""
from __future__ import annotations

import datetime as dt, hashlib, json, os, pathlib, secrets, sys, tempfile, uuid

from . import ledgerio, redact, usagefile

SCHEMA = "taskrail.impact.report/1"
MONEY = ("actual", "modeled", "subscription")
CLASSES = ("verified", "estimated", "manual")
DAY = dt.timedelta(days=1)


def home():
    if os.environ.get("TASKRAIL_IMPACT_HOME"):
        return pathlib.Path(os.environ["TASKRAIL_IMPACT_HOME"])
    # follow TASKRAIL_HOME like the router, resources and onboarding do (an isolated home must not touch the real store)
    return pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail") / "impact"


def _atomic_write(path, text):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _append(path, obj):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(obj, sort_keys=True) + "\n"
    if path.exists() and path.stat().st_size:
        with open(path, "rb") as fh:
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":  # a previous write was interrupted mid-line: start on a fresh line
                line = "\n" + line
    with open(path, "a", encoding="utf-8") as fh:  # one write per line: an interrupted write leaves at most one torn line
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def _read_json(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def chash(obj):
    keep = {k: v for k, v in obj.items() if k not in ("recorded_at", "revision", "origin", "row")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]


# ---------------------------------------------------------------- config and identity

def config():
    p = home() / "config.json"
    c = _read_json(p, {})
    if not c.get("installation_id"):
        c = {"installation_id": "inst_" + uuid.uuid4().hex, "consent": "private", "endpoint": None, "categories_excluded": [],
             "baseline": None, "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **c}
        _atomic_write(p, json.dumps(c, indent=1))
    return c


def save_config(c):
    _atomic_write(home() / "config.json", json.dumps(c, indent=1))


def set_consent(mode):
    if mode not in ("private", "once", "weekly", "monthly"):
        raise ValueError("consent must be private, once, weekly or monthly")
    c = config()
    c["consent"] = "private" if mode == "once" else mode  # "once" is a single approval, never stored as standing consent
    save_config(c)
    return c


def reporter(create=False, restore=None):
    """Optional reporter identity: a random id plus a secret. Only sha256(secret) is ever sent; the secret authorizes
    corrections and deletion. restore='id:secret' links this installation to an existing identity (moving machines)."""
    c = config()
    if restore:
        rid, sec = restore.split(":", 1)
        c["reporter"] = {"id": rid, "secret": sec}
        save_config(c)
    elif create and not c.get("reporter"):
        c["reporter"] = {"id": "rep_" + secrets.token_hex(8), "secret": secrets.token_hex(24)}
        save_config(c)
    return c.get("reporter")


def auth_proof(c):
    """Hash sent with reports: the installation's (or linked reporter's) secret, hashed. A visible id alone authorizes nothing."""
    sec = (c.get("reporter") or {}).get("secret")
    if not sec:
        if not c.get("install_secret"):
            c["install_secret"] = secrets.token_hex(24)
            save_config(c)
        sec = c["install_secret"]
    return hashlib.sha256(sec.encode()).hexdigest()


# ---------------------------------------------------------------- receipts

def receipts_path():
    return home() / "receipts.jsonl"


USAGE_AMOUNTS = ("fresh", "cache_read", "cache_write", "output", "usd", "calls", "unreported")


def _plausible(v, field):
    """An amount that one row can have (or none given): the ledger's own rule, with a bound no real row reaches (tokens, dollars)."""
    return v is None or not ledgerio._bad_amounts({"usd": v}) and v <= (1e6 if field == "usd" else 1e12)


def load_receipts():
    """Current state: newest revision per receipt_id; withdrawn ids removed. Torn or malformed lines are skipped,
    and so are usage receipts with impossible amounts, which earlier versions could import."""
    cur = {}
    p = receipts_path()
    if not p.exists():
        return cur
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except (ValueError, RecursionError):
            continue
        rid = r.get("receipt_id") if isinstance(r, dict) else None
        if not rid or r.get("kind") == "usage" and not all(_plausible(r.get(k), k) for k in USAGE_AMOUNTS):
            continue
        if r.get("kind") == "withdraw":
            cur.pop(rid, None)
            continue
        if rid not in cur or r.get("revision", 1) >= cur[rid].get("revision", 1):
            cur[rid] = r
    return cur


def record(r):
    """Idempotent: an identical receipt is not written again; a changed one is written as the next revision."""
    cur = load_receipts()
    old = cur.get(r["receipt_id"])
    if old and chash(old) == chash(r):
        return False
    r = {**r, "revision": (old.get("revision", 1) + 1) if old else 1,
         "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    _append(receipts_path(), r)
    return True


def withdraw(receipt_id, reason):
    _append(receipts_path(), {"receipt_id": receipt_id, "kind": "withdraw", "reason": reason,
                              "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})


def rid(*parts):
    return "r_" + hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:24]


def _day(ts):
    if isinstance(ts, (int, float)):
        return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat()
    return str(ts)[:10]


def ingest_ledger(path, boundary="taskrail_worker", money="modeled", warn=False):
    """Import settled rows of a TaskRail spend ledger as usage receipts. Idempotent. A receipt belongs to its ledger (`origin`, a hash
    of the ledger's first row, so a copy on another machine or path is the same ledger) and to the row id. A row id is counted once
    over all ledgers: the same row in a second ledger adds nothing, and only the ledger it came from can revise it."""
    n = refused = 0
    p = pathlib.Path(os.path.expanduser(path))
    rows, bad = ledgerio.read_ledger(p, record=False)  # somebody else's file perhaps: nothing is written next to it
    if not rows:
        return 0
    origin = hashlib.sha256(json.dumps(rows[0], sort_keys=True).encode()).hexdigest()[:24]
    known = {r.get("row") or r["receipt_id"]: r for r in load_receipts().values() if r.get("kind") == "usage"}  # before origins the id was the row key
    for r in usagefile.corrected(rows):
        if r.get("kind") != "settle" or not r.get("id"):
            continue
        try:
            day = dt.date.fromisoformat(_day(r.get("ts") or r.get("date") or "")).isoformat()
        except (ValueError, OverflowError, OSError):
            day = None
        if not day or not all(_plausible(r.get(k), k) for k in ledgerio.AMOUNT_FIELDS):
            refused += 1
            continue
        row = rid("ledger", r["id"])
        old = known.get(row)
        u = {"receipt_id": old["receipt_id"] if old else rid("ledger", origin, r["id"]), "kind": "usage", "day": day,
             "boundary": boundary, "money": money, "model": r.get("model", ""), "fresh": max(0, (r.get("in") or 0) - (r.get("cached") or 0) - (r.get("cache_write") or 0)),
             "cache_read": r.get("cached") or 0, "cache_write": r.get("cache_write") or 0, "output": r.get("out") or 0,
             "usd": round(float(r.get("usd") or 0), 6), "calls": r.get("requests") or 1, "failed": (r.get("exit") or 0) != 0}
        if r.get("usage") in ("unknown", "partial") or str(u["model"]).startswith("cli:") and r.get("usage") is None and not (r.get("in") or r.get("out")):
            u["unreported"] = u["calls"]  # zeros here mean that no count was given
        same = old and chash(old) == chash(u)
        if same and old.get("origin"):
            continue
        if old and not same and old.get("origin") != origin:  # another ledger's row, or a receipt from before origins that this row does not match
            refused += 1
            continue
        u.update(origin=origin, row=row)
        if same:  # a receipt from before origins: it keeps its id and revision and only gets its origin
            _append(receipts_path(), {**old, "origin": origin, "row": row})
        elif record(u):
            n += 1
        known[row] = u
    if warn and (bad or refused):
        print(f"warning: {len(bad) + refused} row(s) of {p.name} not imported: malformed, impossible amounts or date, or in conflict with a receipt "
              "from another ledger", file=sys.stderr)
    return n


def add_saving(source_key, period_start, period_end, baseline_usd, actual_usd, overhead_usd=0.0, cls="estimated",
               money="modeled", method="", baseline_version="", boundary="taskrail_worker", outcomes=None, limitations="", workflow=""):
    if cls not in CLASSES or money not in MONEY:
        raise ValueError("bad class or money kind")
    s = {"receipt_id": rid("saving", source_key), "kind": "saving", "period": [period_start, period_end], "day": period_start,
         "baseline_usd": round(float(baseline_usd), 6), "actual_usd": round(float(actual_usd), 6),
         "overhead_usd": round(float(overhead_usd), 6), "net_usd": round(float(baseline_usd) - float(actual_usd) - float(overhead_usd), 6),
         "class": cls, "money": money, "method": method, "baseline_version": baseline_version, "boundary": boundary,
         "outcomes": outcomes or {}, "limitations": limitations, "workflow": hashlib.sha256(workflow.encode()).hexdigest()[:12] if workflow else ""}
    record(s)
    return s


def apply_baseline_ratio():
    """If the user configured a baseline (reduction measured in a matched comparison for this kind of work), derive ESTIMATED
    daily savings for TaskRail-managed worker usage: baseline = actual / (1 - reduction). Off unless configured."""
    b = config().get("baseline")
    if not b:
        return 0
    red = float(b["reduction"])
    by_day = {}
    for r in load_receipts().values():
        if r["kind"] == "usage" and r["boundary"] == b.get("boundary", "taskrail_worker") and r.get("money") == b.get("money", "modeled"):
            by_day[r["day"]] = by_day.get(r["day"], 0.0) + r["usd"]
    n = 0
    for day, usd in by_day.items():
        if usd <= 0:
            continue
        end = (dt.date.fromisoformat(day) + DAY).isoformat()
        add_saving(f"ratio|{b['version']}|{day}", day, end, usd / (1 - red), usd, 0.0, "estimated", b.get("money", "modeled"),
                   method=f"matched-comparison reduction {red:.0%} applied to managed-worker spend", baseline_version=b["version"],
                   limitations=b.get("limitations", "ratio measured on other tasks; quality not re-verified per task"))
        n += 1
    return n


# ---------------------------------------------------------------- statistics

def _overlap_days(p0, p1, w0, w1):
    a, b = max(p0, w0), min(p1, w1)
    return max(0, (b - a).days)


def window_net(savings, w0, w1):
    """Net savings falling in [w0, w1), pro-rated by days for receipts whose period straddles the window."""
    out = {}
    for s in savings:
        p0, p1 = dt.date.fromisoformat(s["period"][0]), dt.date.fromisoformat(s["period"][1])
        span = max(1, (p1 - p0).days)
        share = _overlap_days(p0, p1, w0, w1) / span
        if share:
            k = (s["class"], s["money"])
            out[k] = out.get(k, 0.0) + s["net_usd"] * share
    return out


def asrr(savings, today, days):
    """Annualized Savings Run Rate over the trailing `days`: net / covered days x 365. Covered days start no earlier than the
    first saving period, so a new user is not annualized over days before they started. Never added to cumulative totals."""
    if not savings:
        return {}
    first = min(dt.date.fromisoformat(s["period"][0]) for s in savings)
    w1 = today
    w0 = max(today - dt.timedelta(days=days), first)
    covered = max(1, (w1 - w0).days)
    return {k: v / covered * 365 for k, v in window_net(savings, w0, w1).items()}, covered


def stats(today=None):
    today = today or dt.datetime.now(dt.timezone.utc).date()
    cur = load_receipts()
    usage = [r for r in cur.values() if r["kind"] == "usage"]
    savings = [r for r in cur.values() if r["kind"] == "saving"]
    week0 = today - dt.timedelta(days=today.weekday())
    month0 = today.replace(day=1)
    res = {"today": today.isoformat(), "this_week": window_net(savings, week0, today + DAY),
           "this_month": window_net(savings, month0, today + DAY), "lifetime": window_net(savings, dt.date(1970, 1, 1), today + DAY),
           "asrr": {}, "usage": {}, "outcomes": {}, "receipts": {"usage": len(usage), "saving": len(savings)}}
    for d in (7, 30, 90):
        r = asrr(savings, today + DAY, d)
        if r:
            res["asrr"][d] = {"by_kind": r[0], "covered_days": r[1], "preliminary": r[1] < 30}
    for r in usage:
        u = res["usage"].setdefault(r["boundary"], dict(calls=0, fresh=0, cache_read=0, cache_write=0, output=0, usd=0.0, failed=0, unreported=0))
        for k in ("calls", "fresh", "cache_read", "cache_write", "output", "unreported"):
            u[k] += r.get(k) or 0
        u["usd"] += r["usd"]
        u["failed"] += 1 if r.get("failed") else 0
    for s in savings:
        for k, v in (s.get("outcomes") or {}).items():
            res["outcomes"][k] = res["outcomes"].get(k, 0) + v
    return res


def _fmt(d):
    if not d:
        return "none recorded"
    return "; ".join(f"${v:,.2f} {money} ({cls})" for (cls, money), v in sorted(d.items()))


def render_stats(res, detail=False):
    L = [f"TaskRail savings (UTC, as of {res['today']}; local data only)"]
    if not res["receipts"]["saving"]:
        L.append("Savings: none recorded yet. Savings need a baseline (a matched comparison, a configured baseline or a manual "
                 "report); resource use alone is not a saving. See `taskrail stats --help`.")
    else:
        L += [f"This week:   {_fmt(res['this_week'])}", f"This month:  {_fmt(res['this_month'])}", f"Lifetime:    {_fmt(res['lifetime'])}"]
        for d, a in res["asrr"].items():
            L.append(f"ASRR {d}d:    {_fmt(a['by_kind'])} per year over {a['covered_days']} covered days"
                     + (" (preliminary: under 30 days)" if a["preliminary"] else "") + " - a run rate, not money saved")
        if res["outcomes"]:
            L.append("Quality:     " + ", ".join(f"{k} {v}" for k, v in res["outcomes"].items()))
    for b, u in res["usage"].items():
        L.append(f"Usage [{b}]: {u['calls']:,} calls, fresh {u['fresh']:,}, cache read {u['cache_read']:,}, cache write {u['cache_write']:,}, "
                 f"output {u['output']:,} tokens, ${u['usd']:,.2f} modeled, {u['failed']} failed"
                 + (f"; tokens are a lower bound, {u['unreported']:,} call(s) gave no complete count" if u["unreported"] else ""))
    if detail:
        L.append(f"Receipts: {res['receipts']['usage']} usage, {res['receipts']['saving']} saving. Store: {home()}")
    L.append("Evidence: verified = matched comparison with deterministic checks; estimated = configured baseline; manual = self-reported. "
             "Actual, modeled and subscription amounts are never added together.")
    return "\n".join(L)


# ---------------------------------------------------------------- reports

def _periods(mode, today, last_end):
    """Complete, non-overlapping reporting periods [start, end) not yet reported."""
    if mode == "weekly":
        end = today - dt.timedelta(days=today.weekday())  # start of this ISO week
    elif mode == "monthly":
        end = today.replace(day=1)
    else:
        end = today
    start = dt.date.fromisoformat(last_end) if last_end else dt.date(1970, 1, 1)
    return (start, end) if end > start else None


def build_report(mode="once", today=None, manual=None):
    """Aggregate report of savings receipts not yet reported (or changed since). Returns None when there is nothing new."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    c = config()
    sub = _read_json(home() / "submitted.json", {"receipts": {}, "last_end": None})
    per = _periods(mode, today, sub.get("last_end"))
    cur = load_receipts()
    items = []
    for s in cur.values():
        if s["kind"] != "saving" or (per and s["period"][1] > per[1].isoformat()):
            continue
        if s.get("category") in c.get("categories_excluded", []):
            continue
        h = chash(s)
        if sub["receipts"].get(s["receipt_id"]) == h:
            continue
        items.append({k: s[k] for k in ("receipt_id", "revision", "period", "baseline_usd", "actual_usd", "overhead_usd", "net_usd",
                                         "class", "money", "boundary", "method", "baseline_version", "outcomes", "limitations", "workflow")})
    items = redact.redact(items)  # free text (method, limitations, outcomes) leaves with the report
    manual = redact.redact(manual)
    withdrawn = sorted(r for r in sub["receipts"] if r not in cur)
    if not items and not withdrawn and not manual:
        return None
    start = min([i["period"][0] for i in items] + ([manual["period"][0]] if manual else []), default=today.isoformat())
    end = max([i["period"][1] for i in items] + ([manual["period"][1]] if manual else []), default=today.isoformat())
    from . import __version__
    body = {"schema": SCHEMA, "installation_id": c["installation_id"], "reporter_id": (c.get("reporter") or {}).get("id"),
            "auth": auth_proof(c), "taskrail_version": __version__, "runtime": "taskrail-cli", "period": [start, end],
            "timezone": "UTC", "cadence": mode, "items": items, "withdrawn": withdrawn, "manual": manual}
    body["report_id"] = "rep_" + hashlib.sha256(json.dumps([c["installation_id"], start, end, mode,
                                                             sorted(i["receipt_id"] for i in items)]).encode()).hexdigest()[:20]
    body["revision"] = sub.get("reports", {}).get(body["report_id"], 0) + 1  # regenerated after a correction: next revision
    return body


def preview(rep):
    if rep is None:
        if not any(r["kind"] == "saving" for r in load_receipts().values()):
            return "Nothing to report: no savings are recorded yet (savings need a baseline; see `taskrail stats --help`)."
        return "Nothing new to report: every savings receipt has already been reported."
    tot = {}
    for i in rep["items"]:
        tot[(i["class"], i["money"])] = tot.get((i["class"], i["money"]), 0) + i["net_usd"]
    return "\n".join([f"Report {rep['report_id']} covering [{rep['period'][0]}, {rep['period'][1]}) UTC, {len(rep['items'])} receipts, "
                      f"{len(rep['withdrawn'])} withdrawals" + (", 1 manual entry" if rep.get("manual") else ""),
                      "Net savings: " + _fmt(tot),
                      "Fields sent: receipt ids (random hashes), periods, USD amounts, evidence class, money kind, method, TaskRail version, "
                      "installation id, optional reporter id, a hash of your local secret.",
                      "Free text (method, limitations) is redacted by pattern; read it above all if you typed it yourself.",
                      "Never sent: prompts, code, conversation text, file paths, hostnames, usernames, credentials, repository names."])


def submit(rep, transport=None):
    """Queue the report in the outbox, then send it if a transport (endpoint) exists. Marks receipts as reported only after
    an acknowledgement. Without an endpoint the report stays queued; nothing leaves the machine."""
    out = home() / "outbox"
    q = out / f"{rep['report_id']}.json"
    _atomic_write(q, json.dumps(rep, indent=1))
    if transport is None:
        return {"status": "queued", "path": str(q)}
    ack = transport(rep)
    if not ack or not ack.get("ok"):
        return {"status": "queued", "path": str(q), "error": (ack or {}).get("error", "no acknowledgement")}
    sub = _read_json(home() / "submitted.json", {"receipts": {}, "last_end": None})
    cur = load_receipts()
    for i in rep["items"]:
        sub["receipts"][i["receipt_id"]] = chash(cur[i["receipt_id"]]) if i["receipt_id"] in cur else None
    for w in rep["withdrawn"]:
        sub["receipts"].pop(w, None)
    sub.setdefault("reports", {})[rep["report_id"]] = rep["revision"]
    if not sub.get("last_end") or rep["period"][1] > sub["last_end"]:
        sub["last_end"] = rep["period"][1]
    _atomic_write(home() / "submitted.json", json.dumps(sub, indent=1))
    _atomic_write(out / "acks" / f"{rep['report_id']}.json", json.dumps(ack, indent=1))
    q.unlink(missing_ok=True)
    return {"status": "submitted", "ack": ack}


def manual_entry(period_start, period_end, net_usd, money, method, receipts=None):
    """Self-reported savings. Labelled manual; annualization is computed, never typed in by the user."""
    days = max(1, (dt.date.fromisoformat(period_end) - dt.date.fromisoformat(period_start)).days)
    return {"period": [period_start, period_end], "net_usd": round(float(net_usd), 2), "money": money, "method": method,
            "class": "manual", "supporting_receipts": receipts or [], "asrr_usd": round(float(net_usd) / days * 365, 2)}


def due(today=None):
    """For automatic weekly or monthly reporting: is a complete period waiting? No network, no inference."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    c = config()
    if c.get("consent") not in ("weekly", "monthly"):
        return False
    sub = _read_json(home() / "submitted.json", {"receipts": {}, "last_end": None})
    per = _periods(c["consent"], today, sub.get("last_end"))
    return bool(per) and build_report(c["consent"], today) is not None


def http_transport(endpoint, timeout=10, tries=3):
    """Bounded-retry JSON POST. Only used when the user configured an endpoint AND chose a sharing mode."""
    import time, urllib.request

    def send(rep):
        data = json.dumps(rep).encode()
        last = None
        for k in range(tries):
            try:
                req = urllib.request.Request(endpoint, data=data, headers={"Content-Type": "application/json",
                                                                           "Idempotency-Key": f"{rep['report_id']}:{rep['revision']}"})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read().decode() or "{}")
            except Exception as e:  # noqa: BLE001 - offline or server error: stay queued
                last = str(e)[:200]
                time.sleep(min(2 ** k, 8))
        return {"ok": False, "error": last}
    return send


def tick():
    """Called at the end of normal TaskRail use: ingest configured ledgers, derive configured estimates and, only if the user
    enabled weekly or monthly sharing AND configured an endpoint, send a due report. Never raises; never calls a model."""
    try:
        c = config()
        for led in c.get("ledgers", []):
            ingest_ledger(led["path"], led.get("boundary", "taskrail_worker"), led.get("money", "modeled"))
        apply_baseline_ratio()
        if due() and c.get("endpoint"):
            rep = build_report(c["consent"])
            if rep:
                submit(rep, http_transport(c["endpoint"]))
        else:
            for q in sorted((home() / "outbox").glob("rep_*.json"))[:3] if c.get("endpoint") and c.get("consent") in ("weekly", "monthly") else []:
                submit(json.loads(q.read_text(encoding="utf-8")), http_transport(c["endpoint"]))
    except Exception:  # noqa: BLE001 - accounting must never interrupt useful work
        pass
