"""Resource accounting: one ledger for subscription, metered, promotional, free and local intelligence.

Why this exists. Different kinds of intelligence have different economics. A prepaid subscription costs nothing at the margin until its allowance
runs short; a metered API bills every token; a promotional credit is free but expires; a free tier is capped; local inference costs compute.
API-equivalent price is a REFERENCE value, never the objective. This module keeps the facts needed to reason about that honestly.

Design rules (each is tested):
  * Every figure carries a quality label: observed (read from a provider or a receipt), calculated (derived by us from observed numbers),
    estimated, reported (stated by a person), or unavailable. A total is only as good as its worst input and says so.
  * Nothing is invented. A subscription's allowance percentage appears only if a provider telemetry record or a person supplied it.
  * Idempotent: every record has a deterministic id; re-ingesting the same transcript, receipt or ledger never double counts.
  * Duplicate sources are never silently merged: a receipt and a native transcript that describe the same session are reconciled by an explicit
    precedence rule and the shadowed record is listed; unattributable look-alikes are only FLAGGED.
  * Malformed or invalid records are preserved in side files and counted in the report, never dropped. Missing telemetry is reported as missing.
  * Concurrency-safe: appends use the shared cross-process lock from ledgerio; check-then-append happens under one lock hold.
  * Provider windows are per account. No two providers are assumed to reset together.
  * Credentials are never read. Only usage fields are parsed from native logs.

Stdlib only. Storage: <home>/resources.jsonl (append-only events), <home>/resources.json (configuration, written by the user).
"""
from __future__ import annotations

import argparse, collections, datetime as dt, glob, hashlib, json, os, pathlib, sys, tempfile, time

from . import boundary, usagefile
from .ledgerio import _open_append, _write_all, file_lock, read_ledger

SCHEMA = 1
QUALITY = ("observed", "calculated", "reported", "estimated", "unavailable")
RANK = {q: i for i, q in enumerate(QUALITY)}  # lower is better; a total takes the worst
MECHANISMS = ("subscription", "metered", "promo", "free", "local")
UTC = dt.timezone.utc
DEFAULT_PRIORITY = ["free", "subscription", "promo", "metered"]  # owner-configurable; see Economics


# ----------------------------------------------------------------------------------------------------------------------------- time helpers
def now_ts():
    return dt.datetime.now(UTC)


def parse_ts(s):
    """ISO-8601 (with Z or offset) or epoch seconds -> aware UTC datetime; None when unparseable."""
    if s is None or isinstance(s, bool):
        return None
    if isinstance(s, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(s), UTC)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        d = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def iso(d):
    return d.astimezone(UTC).isoformat(timespec="seconds")


def home_dir(home=None):
    return pathlib.Path(os.path.expanduser(home or os.environ.get("TASKRAIL_HOME") or "~/.taskrail"))


def eid_of(*parts):
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8", "replace")).hexdigest()[:24]


# ----------------------------------------------------------------------------------------------------------------------------- configuration
def load_config(home=None):
    p = home_dir(home) / "resources.json"
    if not p.exists():  # zero-config use: the router's own ledger in this home is the one source every install has
        return {"accounts": {}, "priority": list(DEFAULT_PRIORITY), "sources": {"ledgers": [str(home_dir(home) / "spend.jsonl")]}}
    cfg = json.loads(p.read_text(encoding="utf-8"))
    cfg.setdefault("accounts", {})
    cfg.setdefault("priority", list(DEFAULT_PRIORITY))
    return cfg


DEFAULT_PRICES = {  # USD per 1M tokens: in, cached (cache read), cache_write, out. REFERENCE list prices; override in resources.json "prices".
    "claude-opus-5-5": dict(i=4.0, cr=0.20, cw=5.0, o=20.0), "claude-sonnet-5-5": dict(i=2.0, cr=0.10, cw=2.5, o=10.0),
    "claude-haiku-5-5": dict(i=0.10, cr=0.01, cw=0.125, o=0.50), "claude-fable-5-2": dict(i=8.0, cr=0.20, cw=10.0, o=40.0),
    "claude-mythos-5-2": dict(i=8.0, cr=0.20, cw=10.0, o=40.0),  # same published price as Fable 5.2
    "claude-opus-4-8": dict(i=5.0, cr=0.50, cw=6.25, o=25.0),
}


def load_prices(cfg, home=None):
    prices = {k: dict(v) for k, v in DEFAULT_PRICES.items()}
    rj = home_dir(home) / "router.json"  # read-only: the router's own price table, when present
    if rj.exists():
        try:
            for m, v in (json.loads(rj.read_text(encoding="utf-8")).get("usd_per_1m") or {}).items():
                prices.setdefault(m, dict(i=v.get("in"), cr=v.get("cached", v.get("in")), cw=v.get("cache_write", (v.get("in") or 0) * 1.25), o=v.get("out")))
        except (ValueError, OSError):
            pass
    for m, v in (cfg.get("prices") or {}).items():
        prices[m] = dict(v)
    return prices


def fresh_input(total_input, cached, cache_write):
    """Input that was neither read from nor written to a cache, for sources whose input total INCLUDES both (OpenAI and Codex usage, router ledger
    rows, usage-wrap receipts). Subtracting only the reads would count every cache write twice: once as input, once as a write."""
    return max(int(total_input or 0) - int(cached or 0) - int(cache_write or 0), 0)


def ref_value(prices, model, t):
    """API-equivalent USD for a token dict, or None when the model has no price (never guessed). `cw1h` (optional) is the part of `cw` written with
    a one-hour lifetime, which Anthropic bills at 2x input instead of the five-minute rate."""
    p = prices.get(model)
    if not p or any(p.get(k) is None for k in ("i", "cr", "cw", "o")):
        return None
    long_w = min(int(t.get("cw1h", 0) or 0), t["cw"])
    return (t["in"] * p["i"] + t["cr"] * p["cr"] + (t["cw"] - long_w) * p["cw"] + long_w * p.get("cw1h", 2 * p["i"]) + t["out"] * p["o"]) / 1e6


# ----------------------------------------------------------------------------------------------------------------------------- store
class Store:
    """Append-only event log. Malformed lines and invalid rows are preserved in side files, never dropped."""

    def __init__(self, home=None):
        self.home = home_dir(home)
        self.path = self.home / "resources.jsonl"
        self.invalid_path = self.home / "resources.jsonl.invalid.jsonl"

    def _existing_ids(self):
        ids = set()
        if self.path.exists():
            for line in self.path.read_bytes().decode("utf-8", "replace").split("\n"):
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("eid"):
                    ids.add(r["eid"])
        return ids

    def append_new(self, rows):
        """Validate, then append rows whose eid is not stored yet, all under ONE lock hold. Returns dict(added, duplicate, invalid)."""
        out = dict(added=0, duplicate=0, invalid=0)
        good, bad = [], []
        for r in rows:
            (good if not validate(r) else bad).append(r)
        self.home.mkdir(parents=True, exist_ok=True)
        with file_lock(self.path):
            seen = self._existing_ids()
            lines = []
            for r in good:
                if r["eid"] in seen:
                    out["duplicate"] += 1
                    continue
                seen.add(r["eid"])
                lines.append(json.dumps(r, separators=(",", ":"), sort_keys=True) + "\n")
            if lines:
                fd = _open_append(self.path)
                try:
                    _write_all(fd, "".join(lines).encode("utf-8"))
                finally:
                    os.close(fd)
            out["added"] = len(lines)
            if bad:
                fd = _open_append(self.invalid_path)
                try:
                    for r in bad:
                        _write_all(fd, (json.dumps({"row": r, "problems": validate(r)}, default=str) + "\n").encode("utf-8"))
                finally:
                    os.close(fd)
                out["invalid"] = len(bad)
        return out

    def archive_derived(self, staged=None, known=None):
        """Keep a full copy of the store (resources.jsonl.bak-<ts>) and replace it, in one atomic step, by the records that cannot be re-derived plus the
        freshly derived ones in the file `staged`. A process killed at any moment leaves either the old store or the complete new one.

        With `staged`, a derived record that its source no longer yields (the raw file was deleted, compressed or moved) is KEPT and marked `source_missing`:
        a rebuild corrects history, it must not lose it. Its values stay as they were imported. Two exceptions: a reservation that has been settled since is
        replaced by the settled row, and a ledger row whose own id now comes, exactly once, from another path (the ledger was moved) by the row read there.
        `known` holds the eids stored before the sources were read; a row added after that is kept without the mark."""
        with file_lock(self.path) as held:
            if not held:
                raise PermissionError(13, "the store is locked by another process; nothing was changed", str(self.path))
            raw = self.path.read_bytes() if self.path.exists() else b""
            if not raw and staged is None:
                return dict(archived=None, kept=0)
            new = pathlib.Path(staged).read_bytes() if staged and pathlib.Path(staged).exists() else b""
            fresh = [json.loads(line) for line in new.splitlines()]
            eids, calls = {r["eid"] for r in fresh}, collections.Counter(ledger_call(r) for r in fresh)
            keep, info = [], dict(archived=None, kept=0, source_missing=0, replaced_reservations=0, moved=0, added_meanwhile=0, malformed_only_in_archive=0)
            for line in raw.decode("utf-8", "replace").split("\n"):
                try:
                    r = json.loads(line)
                except ValueError:
                    info["malformed_only_in_archive"] += bool(line.strip())
                    continue
                if not isinstance(r, dict) or r.get("eid") in eids or r.get("kind") == "reconcile":
                    continue
                if r.get("source") == "manual" or r.get("kind") in ("credit", "human", "validation"):
                    keep.append(line + "\n")
                    info["kept"] += 1
                elif staged and ledger_call(r) and any(calls[ledger_call(r, k)] == 1 for k in LATER.get(ledger_call(r)[1], ())):
                    info["replaced_reservations"] += 1
                elif staged and ledger_call(r) and calls[ledger_call(r)] == 1:
                    info["moved"] += 1
                elif staged and known is not None and r.get("eid") not in known:
                    keep.append(line + "\n")
                    info["added_meanwhile"] += 1
                elif staged:
                    keep.append(json.dumps({**r, "source_missing": True}, separators=(",", ":"), sort_keys=True) + "\n")
                    info["source_missing"] += 1
            if raw:
                n = int(time.time())
                while os.path.exists(f"{self.path}.bak-{n}"):  # two rebuilds in one second must not share an archive
                    n += 1
                info["archived"] = f"{self.path}.bak-{n}"
                self._write_synced(info["archived"], raw)
            tmp = f"{self.path}.new-{os.getpid()}"
            self._write_synced(tmp, "".join(keep).encode("utf-8") + new)
            for attempt in range(50):
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:  # Windows: a reader has the store open
                    if attempt == 49:
                        os.unlink(tmp)
                        raise
                    time.sleep(0.1)
            if os.name != "nt":  # make the renamed entries themselves durable
                fd = os.open(self.home, os.O_RDONLY)
                os.fsync(fd)
                os.close(fd)
            return info

    @staticmethod
    def _write_synced(path, data):
        with open(path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())

    def load(self):
        """-> (events, issues). issues = dict(malformed=[...], invalid=N). Malformed lines are quarantined by ledgerio and flagged."""
        rows, bad = read_ledger(self.path, record=True) if self.path.exists() else ([], [])
        events, invalid, seen = [], 0, set()
        for r in rows:
            if validate(r):
                invalid += 1
            elif r["eid"] not in seen:   # two imports that could not wait for each other may both have stored it
                seen.add(r["eid"])
                events.append(r)
        if self.invalid_path.exists():
            invalid += sum(1 for _ in open(self.invalid_path, encoding="utf-8", errors="replace"))
        return events, dict(malformed=bad, invalid=invalid, source_missing=sum(1 for e in events if e.get("source_missing")))


LATER = {"reservation": ("settle", "correction"), "settle": ("correction",)}  # the rows of the same call that replace a router-ledger row


def later_natives(r):
    """For a router-ledger row: the native ids of the rows that replace it. Empty for every other record."""
    head, _, kind = str(r.get("native") or "").rpartition(":")
    return [f"{head}:{k}" for k in LATER.get(kind, ())] if r.get("source") == "router_ledger" else []


def ledger_call(r, kind=None):
    """(id, kind) of a router-ledger row, whatever folder the ledger is in; None when the row has no id of its own (its line number stands in, which proves nothing)."""
    rid, _, k = str(r.get("native") or "").split(":", 2)[-1].rpartition(":")
    return (rid, kind or k) if r.get("source") == "router_ledger" and rid and not rid.isdigit() else None


def validate(r):
    """List of problems; empty = valid. Strict about types so a broken record cannot corrupt a total."""
    p = []
    if not isinstance(r, dict):
        return ["not an object"]
    if not r.get("eid"):
        p.append("missing eid")
    kind = r.get("kind")
    if kind not in ("usage", "allowance", "credit", "human", "reconcile", "validation"):
        p.append(f"unknown kind {kind!r}")
        return p
    if parse_ts(r.get("ts")) is None:
        p.append("unparseable ts")
    if kind != "reconcile" and not isinstance(r.get("account"), str):
        p.append("missing account")
    if kind == "usage":
        t = r.get("tokens")
        if not isinstance(t, dict) or any(not isinstance(t.get(k), int) or isinstance(t.get(k), bool) or t.get(k) < 0 for k in ("in", "out", "cr", "cw")):
            p.append("tokens must be non-negative integers in/out/cr/cw")
        for k in ("usd_metered", "promo_usd", "ref_usd", "local_usd", "human_s"):
            v = r.get(k)
            if v is not None and (not isinstance(v, (int, float)) or isinstance(v, bool) or v < 0 or v != v):
                p.append(f"{k} must be a non-negative number or null")
    elif kind == "allowance":
        v = r.get("used_pct")
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 100:
            p.append("used_pct must be 0..100")
        if parse_ts(r.get("resets_at")) is None:
            p.append("unparseable resets_at")
        if not isinstance(r.get("window_minutes"), int):
            p.append("window_minutes must be an integer")
    elif kind == "credit":
        if r.get("usd") is not None and (not isinstance(r["usd"], (int, float)) or r["usd"] < 0):
            p.append("credit usd must be non-negative")
        if r.get("expires") is not None and parse_ts(r.get("expires")) is None:
            p.append("unparseable expires")
    return p


def usage_row(*, source, native, ts, account, model, tokens, mechanism, provider="", session="", parent="", run="", project="", usd_metered=None,
              promo_usd=None, ref_usd=None, local_usd=None, human_s=None, q=None, via="", extra=None, family=""):
    t = {k: int(tokens.get(k, 0) or 0) for k in ("in", "out", "cr", "cw")}
    return {"schema": SCHEMA, "eid": eid_of("usage", source, native), "kind": "usage", "ts": iso(parse_ts(ts)) if parse_ts(ts) else str(ts), "source": source,
            "native": str(native), "account": account, "provider": provider, "model": model or "unknown", "mechanism": mechanism, "session": session,
            "parent": parent, "run": run, "project": project, "tokens": t, "usd_metered": usd_metered, "promo_usd": promo_usd, "ref_usd": ref_usd,
            "local_usd": local_usd, "human_s": human_s, "q": q or {}, "via": via, "family": family, **({"extra": extra} if extra else {})}


# ----------------------------------------------------------------------------------------------------------------------------- ingestion
def ingest_claude(cfg, prices, projects_dir=None, account="claude_code", since=None):
    """Claude Code transcripts: usage per assistant message, deduplicated by message id across every file (resumed and compacted sessions replay
    earlier messages, so ids repeat). Subagent files carry their parent session id. Only usage fields are read."""
    root = pathlib.Path(os.path.expanduser(projects_dir or "~/.claude/projects"))
    acct = cfg["accounts"].get(account, {})
    rows, seen = [], set()
    for f in sorted(glob.glob(str(root / "**" / "*.jsonl"), recursive=True)):
        fp = pathlib.Path(f)
        if since and fp.stat().st_mtime < since.timestamp():
            continue
        parts = fp.relative_to(root).parts
        project = parts[0] if len(parts) > 1 else ""
        sub = "subagents" in parts
        parent = fp.parent.parent.name if sub else ""
        session = parent if sub else fp.stem
        for line in open(fp, encoding="utf-8", errors="replace"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            m = r.get("message") if isinstance(r, dict) else None
            u = (m or {}).get("usage") if isinstance(m, dict) else None
            if not isinstance(u, dict) or r.get("type") != "assistant":
                continue
            mid = m.get("id") or r.get("uuid")
            if not mid or mid in seen:
                continue
            seen.add(mid)
            t = dict(**{"in": u.get("input_tokens", 0), "out": u.get("output_tokens", 0), "cr": u.get("cache_read_input_tokens", 0), "cw": u.get("cache_creation_input_tokens", 0)})
            split = u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}
            w1h = int(split.get("ephemeral_1h_input_tokens") or 0)
            ref = ref_value(prices, m.get("model"), {**{k: int(t[k] or 0) for k in t}, "cw1h": w1h})
            rows.append(usage_row(source="claude_transcript", native=mid, ts=r.get("timestamp") or "1970-01-01T00:00:00Z", account=account, model=m.get("model"), tokens=t,
                                  mechanism=acct.get("mechanism", "subscription"), provider="anthropic", family="claude", session=session, parent=parent, project=project,
                                  usd_metered=0.0 if acct.get("mechanism", "subscription") == "subscription" else None, ref_usd=ref,
                                  q={"tokens": "observed", "usd_metered": "calculated", "ref_usd": "calculated" if ref is not None else "unavailable"},
                                  extra={"cache_write_1h": w1h} if w1h else None))
    return rows


def ingest_codex(cfg, prices, sessions_dir=None, since=None):
    """Codex CLI rollouts: each distinct cumulative total is one model call; rate_limits are provider-reported allowance observations.
    Credentials (auth.json) are never opened. Only token_count events and the session id are read."""
    root = pathlib.Path(os.path.expanduser(sessions_dir or "~/.codex/sessions"))
    plan_map = (cfg.get("codex") or {}).get("plan_accounts") or {"pro": "codex_pro"}
    rows = []

    def account_for(plan, ts):
        """plan name -> account. An entry may be {"account": A, "active_from": ISO}: usage BEFORE active_from belongs to '<A>_prior', because the same plan name can
        span different subscription periods and the current subscription must not be credited with an earlier one's usage."""
        m = plan_map.get(plan)
        if m is None:
            return f"codex:{plan or 'unknown'}"
        if isinstance(m, str):
            return m
        start, when = parse_ts(m.get("active_from")), parse_ts(ts)
        return m["account"] if (start is None or (when and when >= start)) else m.get("prior_account", f"{m['account']}_prior")
    for f in sorted(glob.glob(str(root / "**" / "*.jsonl"), recursive=True)):
        fp = pathlib.Path(f)
        if since and fp.stat().st_mtime < since.timestamp():
            continue
        session, model, last_allow, seen_totals = fp.stem.split("-", 1)[-1][-36:], None, {}, set()
        for line in open(fp, encoding="utf-8", errors="replace"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            p = r.get("payload") if isinstance(r, dict) else None
            if not isinstance(p, dict):
                continue
            if r.get("type") == "session_meta" and p.get("id"):
                session = p["id"]
            if p.get("model") and isinstance(p["model"], str):
                model = p["model"]
            if p.get("type") != "token_count":
                continue
            rl = p.get("rate_limits") or {}
            plan = rl.get("plan_type") if isinstance(rl, dict) else None
            account = account_for(plan, r.get("timestamp"))
            for slot in ("primary", "secondary"):
                w = rl.get(slot) if isinstance(rl, dict) else None
                if isinstance(w, dict) and w.get("resets_at") is not None and w.get("used_percent") is not None:
                    last_allow[(slot, w["resets_at"])] = (r.get("timestamp"), account, plan, w)
            info = p.get("info") or {}
            tot, last = info.get("total_token_usage"), info.get("last_token_usage")
            if not isinstance(tot, dict) or not isinstance(last, dict) or tot.get("total_tokens") in seen_totals:
                continue
            seen_totals.add(tot.get("total_tokens"))
            cached = last.get("cached_input_tokens", 0) or 0
            write = last.get("cache_write_input_tokens", 0) or 0  # like cached_input_tokens, a part of input_tokens, not an addition to it
            t = {"in": fresh_input(last.get("input_tokens"), cached, write), "out": last.get("output_tokens", 0) or 0, "cr": cached, "cw": write}
            acct_cfg = cfg["accounts"].get(account, {})
            mech = acct_cfg.get("mechanism", "subscription")
            ref = ref_value(prices, model, t)
            rows.append(usage_row(source="codex_session", native=f"{session}:{tot.get('total_tokens')}", ts=r.get("timestamp") or "1970-01-01T00:00:00Z", account=account, model=model,
                                  tokens=t, mechanism=mech, provider="openai", family="codex", session=session, usd_metered=0.0 if mech == "subscription" else None, ref_usd=ref,
                                  q={"tokens": "observed", "usd_metered": "calculated", "ref_usd": "calculated" if ref is not None else "unavailable"},
                                  extra={"reasoning_out": last.get("reasoning_output_tokens", 0)}))
        for (slot, resets), (ts, account, plan, w) in last_allow.items():
            rows.append({"schema": SCHEMA, "eid": eid_of("allow", "codex", session, slot, resets, w.get("used_percent")), "kind": "allowance", "ts": iso(parse_ts(ts) or now_ts()),
                         "account": account, "source": "codex_session", "window": "weekly" if w.get("window_minutes") == 10080 else f"{w.get('window_minutes')}m",
                         "window_minutes": int(w.get("window_minutes") or 0), "used_pct": float(w["used_percent"]), "resets_at": iso(parse_ts(resets)) if parse_ts(resets) else str(resets),
                         "quality": "observed", "plan": plan})
    return rows


def ingest_ledger(cfg, prices, path, account_defaults=None):
    """TaskRail router spend ledgers (reservation/settle rows). A settle replaces its reservation; an unsettled reservation is kept as an ESTIMATE."""
    rows_in, bad = read_ledger(path, record=False)
    rows_in = usagefile.corrected(rows_in)
    settled = {r.get("id") for r in rows_in if r.get("kind") == "settle"}
    router_accounts = {}
    try:
        rj = json.loads((pathlib.Path(path).parent / "router.json").read_text(encoding="utf-8"))
        router_accounts = {k: v for k, v in (rj.get("accounts") or {}).items() if isinstance(v, dict)}
    except (OSError, ValueError):
        pass
    out = []
    for i, r in enumerate(rows_in):
        k = r.get("kind")
        if k == "reservation" and r.get("id") in settled:
            continue
        if k not in ("reservation", "settle", None):
            continue
        acct = r.get("account") or "unattributed_legacy"  # the oldest ledger format has no account and no usd: never guessed to be free or paid
        a = cfg["accounts"].get(acct, (account_defaults or {}).get(acct, {}))
        if not a.get("mechanism"):  # the router's own account flags are authoritative when resources.json is silent: never call a subscription CLI lane 'free'
            ra = router_accounts.get(acct, {})
            a = {**a, **({"mechanism": "subscription"} if ra.get("subscription") else {"mechanism": "metered"} if ra.get("paid") else {})}
        mech = a.get("mechanism") or ("unknown" if r.get("usd") is None else "free" if r.get("usd") == 0 else "metered")
        cached = int(r.get("cached") or 0)
        write = int(r.get("cache_write") or 0)  # the router's `in` includes cache reads AND cache writes (router.Agent.usd)
        t = {"in": fresh_input(r.get("in"), cached, write), "out": int(r.get("out") or 0), "cr": cached, "cw": write}
        usd = r.get("usd")
        cli = str(r.get("model") or "").startswith("cli:")
        blank = r.get("usage") == "unknown" or cli and r.get("usage") is None and not (r.get("in") or r.get("out"))  # a CLI that gave no count is booked with zeros
        est = k == "reservation" or r.get("usage") in ("unknown", "partial") and mech not in ("free", "subscription")  # the charge of a request whose use is not fully known
        native = f"{hashlib.sha1(str(pathlib.Path(path).resolve()).encode()).hexdigest()[:8]}:{pathlib.Path(path).name}:{r.get('id') or i}:{'correction' if r.get('corrected') else k}"  # path-qualified: same-named ledgers never collide
        ref = ref_value(prices, r.get("model"), t)
        if mech == "metered" and usd is not None and not est:
            ref = usd  # for a metered lane the billed amount IS the API-equivalent; never let a generic table disagree with the invoice
        out.append(usage_row(source="router_ledger", native=native, ts=r.get("ts") or r.get("date") or "1970-01-01", account=acct, model=r.get("model"), tokens=t, mechanism=mech,
                             provider=a.get("provider", ""), family=str(r.get("family") or ""), session=str(r.get("native_session") or ""), run=str(r.get("label") or ""), usd_metered=(usd if mech == "metered" else 0.0 if mech in ("free", "subscription") else None),
                             promo_usd=(usd if mech == "promo" else None), ref_usd=ref, via="taskrail" if r.get("account") else "",
                             q={"tokens": "unavailable" if blank else "estimated" if est or r.get("usage") == "partial" else "observed", "usd_metered": "estimated" if est else "calculated", "ref_usd": "calculated" if ref is not None else "unavailable"}))
    return out, bad


def _receipt_counts(j):
    """tokens/input/cached/output/cache_write of a receipt, or None when one of them is not a possible count."""
    vals = {k: j.get(k) for k in ("tokens", "input", "cached", "output", "cache_write")}
    if j.get("tokens", 0) is None and vals["input"] is None:
        return None
    return None if any(v is not None and usagefile.problem(v) for v in vals.values()) else {k: v if v is None else int(v) for k, v in vals.items()}


def ingest_receipts(cfg, prices, directory, account=None):
    """usage-wrap receipts (`{tokens,input,cached,output,source}` JSON files). A receipt may name `session`, the native session it covers; reconcile() then
    shadows the native transcript rows so the same tokens are not counted twice."""
    out = []
    for f in sorted(glob.glob(str(pathlib.Path(directory) / "**" / "*.json"), recursive=True)):
        try:
            j = usagefile.load(f)
        except (ValueError, OSError, RecursionError):
            continue
        if not isinstance(j, dict) or "input" not in j and "tokens" not in j or "run_id" in j:  # run.json repeats the count of the usage.json next to it
            continue
        acct = account or j.get("account") or {"codex": "codex_pro", "claude": "claude_code"}.get(j.get("source"), "unknown")
        a = cfg["accounts"].get(acct, {})
        n = _receipt_counts(j)
        c = n or {}
        cached = c.get("cached") or 0
        write, inp, outp = c.get("cache_write") or 0, c.get("input") or 0, c.get("output") or 0
        split = c.get("input") is not None or c.get("output") is not None
        if not split:
            inp = c.get("tokens") or 0  # only a total: counted, but how it divides is unknown
        old = cached and c.get("tokens") == inp + cached + outp and "unsplit" not in j
        rest = 0 if old else max(0, (c.get("tokens") or 0) - inp - outp)
        inp += rest  # several workers, one of which gave only a total (0.2.0 and older added the cache reads to `tokens` once more: no remainder)
        if old and j.get("source") == "claude":
            fresh = inp  # written by 0.2.0 or older, where a Claude receipt's `input` did not include cache reads
        else:
            fresh = fresh_input(inp, cached, write)
        t = {"in": fresh, "out": outp, "cr": cached, "cw": write}
        st = pathlib.Path(f).stat().st_mtime
        low = usagefile.outstanding(f)
        folder = pathlib.Path(f).parent.name  # two runs may report the same numbers: the run id tells them apart, the content does not
        native = hashlib.sha256(pathlib.Path(f).read_bytes()).hexdigest()[:20] + (":" + folder if usagefile.RUN_DIR.fullmatch(folder) else "")
        out.append(usage_row(source="receipt", native=native, ts=iso(dt.datetime.fromtimestamp(st, UTC)), account=acct,
                             model=j.get("model"), tokens=t, mechanism=a.get("mechanism", "subscription"), provider=a.get("provider", ""), family=str(j.get("source") or ""), session=str(j.get("session") or ""), run=str(j.get("run") or ""),
                             project=str(j.get("project") or ""), via="taskrail", usd_metered=0.0 if a.get("mechanism", "subscription") == "subscription" else None,
                             q={"tokens": "observed" if (c.get("input") is not None or c.get("tokens") == 0) and not low and not rest else "estimated", "usd_metered": "calculated", "ref_usd": "unavailable"}))
        if n is None:  # an impossible count: Store keeps the row with the invalid ones and counts it there, not in a total
            out[-1]["tokens"] = {"in": None, "out": None, "cr": None, "cw": None}
    return out


# ----------------------------------------------------------------------------------------------------------------------------- reconciliation
def _owner(e):
    """The account of a record; the time before an account's `active_from` (`<account>_prior`) is the same login."""
    return str(e.get("account") or "").removesuffix("_prior")


def reconcile(events):
    """Return (kept, shadowed, flagged). Precedence when two sources describe the same native session: native per-call records beat receipt aggregates
    (they are finer grained), when both name the same account. A receipt with no matching session id is never removed; a near-identical total from a different source is only FLAGGED.
    A reservation imported while its call was open is shadowed once the settled row of the same call is stored."""
    usage = [e for e in events if e["kind"] == "usage"]
    native_sessions = collections.defaultdict(set)
    for e in usage:
        if e["source"] in ("claude_transcript", "codex_session") and e["session"]:
            native_sessions[(e.get("family"), e["session"])].add(_owner(e))

    def same_account(e, owners):  # a session resumed under another account is other usage; a plan without a configured account can be any
        return _owner(e) in owners or any(o.startswith("codex:") for o in owners)
    kept, shadowed, link = [], [], {}
    natives_stored = {e["native"] for e in usage if e.get("native")}
    run_receipts = {e["native"].split(":")[0] for e in usage if e["source"] == "receipt" and ":" in e["native"]}  # older versions stored the same receipt without its run
    best = {}  # a run's file read while it was still growing: only its largest state counts
    for e in usage:
        if e["source"] == "receipt" and ":" in e["native"]:
            k = e["native"].split(":")[1]
            if k not in best or sum(e["tokens"].values()) > sum(best[k]["tokens"].values()):
                best[k] = e
    for e in usage:
        if e["source"] == "receipt" and ":" in e["native"] and best[e["native"].split(":")[1]] is not e:
            shadowed.append(e)
        elif any(n in natives_stored for n in later_natives(e)) or e["source"] == "receipt" and ":" not in e["native"] and e["native"] in run_receipts:
            shadowed.append(e)
        elif e["source"] in ("receipt", "router_ledger") and e["session"] and same_account(e, native_sessions.get((e.get("family"), e["session"]), ())):
            shadowed.append(e)
            link[(e.get("family"), e["session"])] = e
        else:
            kept.append(e)
    # the native record is the finer-grained truth; it inherits the TaskRail attribution (run, via) of the receipt it shadows
    kept = [dict(e, via="taskrail", run=e.get("run") or link[(e.get("family"), e["session"])].get("run", "")) if (e.get("family"), e["session"]) in link and e["source"] in ("claude_transcript", "codex_session")
            and same_account(link[(e.get("family"), e["session"])], {_owner(e)}) else e for e in kept]
    flagged = []
    receipts = [e for e in kept if e["source"] == "receipt"]
    natives = collections.defaultdict(lambda: collections.Counter())
    for e in kept:
        if e["source"] in ("claude_transcript", "codex_session"):
            natives[(e.get("family"), e["session"])].update(e["tokens"])
    for r in receipts:
        rt = sum(r["tokens"].values())
        for (fam, sess), tc in natives.items():
            nt = sum(tc.values())
            if fam and fam == r.get("family") and rt and abs(nt - rt) <= 0.02 * rt:
                flagged.append((r["eid"], sess))
    return kept, shadowed, flagged


# ----------------------------------------------------------------------------------------------------------------------------- windows
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def latest_allowance(events, account, window="weekly", at=None):
    """Most recent provider observation for the account/window. 'stale' when its reset time already passed (the window rolled over and the new
    window's usage was NOT observed)."""
    at = at or now_ts()
    obs = [e for e in events if e["kind"] == "allowance" and e["account"] == account and e.get("window") == window]
    if not obs:
        return None
    # newest by reset time, then by observation time: the freshest window wins, within it the latest percentage
    e = max(obs, key=lambda x: (parse_ts(x["resets_at"]), parse_ts(x["ts"]), x["used_pct"]))
    resets = parse_ts(e["resets_at"])
    return dict(used_pct=e["used_pct"], resets_at=resets, observed_at=parse_ts(e["ts"]), quality=e.get("quality", "observed"), stale=resets <= at, source=e.get("source"),
                window_minutes=e["window_minutes"])


def window_bounds(kind, now, cfg=None, account=None, events=None):
    """(start, end, basis) for 'provider' | 'calendar' | 'rolling7' | 'billing' | 'day'. 'provider' uses the account's own observed reset time, else its
    configured anchor, else returns (None, None, 'unavailable'). Nothing assumes a shared reset day."""
    if kind == "rolling7":
        return now - dt.timedelta(days=7), now, "calculated"
    if kind == "day":
        s = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return s, s + dt.timedelta(days=1), "calculated"
    if kind == "calendar":
        s = (now - dt.timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        return s, s + dt.timedelta(days=7), "calculated"
    acct = (cfg or {}).get("accounts", {}).get(account or "", {})
    if kind == "billing":
        day = int(acct.get("billing_anchor_day") or 0)
        if not day:
            return None, None, "unavailable"
        y, m = now.year, now.month
        s = dt.datetime(y, m, min(day, 28), tzinfo=UTC)
        if s > now:
            y, m = (y - 1, 12) if m == 1 else (y, m - 1)
            s = dt.datetime(y, m, min(day, 28), tzinfo=UTC)
        ny, nm = (s.year + 1, 1) if s.month == 12 else (s.year, s.month + 1)
        return s, dt.datetime(ny, nm, min(day, 28), tzinfo=UTC), "calculated"
    if kind == "provider":
        la = latest_allowance(events or [], account, "weekly", now) if account else None
        if la and not la["stale"]:
            return la["resets_at"] - dt.timedelta(minutes=la["window_minutes"]), la["resets_at"], "observed"
        rule = (acct.get("weekly_reset") or {})
        if rule.get("weekday") in WEEKDAYS:
            hh, mm = (rule.get("time") or "00:00").split(":")
            s = (now - dt.timedelta(days=(now.weekday() - WEEKDAYS.index(rule["weekday"])) % 7)).replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if s > now:
                s -= dt.timedelta(days=7)
            return s, s + dt.timedelta(days=7), "estimated"  # a configured rule is not provider-confirmed
        return None, None, "unavailable"
    raise ValueError(kind)


# ----------------------------------------------------------------------------------------------------------------------------- aggregation
def _worst(qs):
    qs = [q for q in qs if q]
    return max(qs, key=lambda q: RANK[q]) if qs else "unavailable"


def total(rows):
    """Sum a list of usage events. Money fields stay None (unavailable) unless at least one row supplies them; quality is the worst contributing."""
    t = collections.Counter()
    money = {k: None for k in ("usd_metered", "promo_usd", "ref_usd", "local_usd", "human_s")}
    qual = collections.defaultdict(list)
    n_unavail = collections.Counter()
    for e in rows:
        t.update(e["tokens"])
        for k in money:
            v = e.get(k)
            if v is None:
                n_unavail[k] += 1
                continue
            money[k] = (money[k] or 0) + v
            qual[k].append((e.get("q") or {}).get(k, "observed"))
    q = {k: ("unavailable" if money[k] is None else _worst(qual[k])) for k in money}
    for k in money:
        if money[k] is not None and n_unavail[k]:
            q[k] = _worst([q[k], "estimated"])  # some rows had no value: the sum is a lower bound, not exact
    toks = {k: int(t[k]) for k in ("in", "out", "cr", "cw")}
    tq = [(e.get("q") or {}).get("tokens", "observed") for e in rows]
    silent = tq.count("unavailable")
    token_q = "unavailable" if silent == len(rows) else _worst([q for q in tq if q != "unavailable"] + (["estimated"] if silent else []))  # known part: a lower bound
    return dict(tokens=toks, processed=sum(toks.values()), n=len(rows), **money, q=q, missing=dict(n_unavail), token_q=token_q, tokens_unreported=silent)


def summarize(home=None, *, window="rolling7", account=None, run=None, session=None, since=None, until=None, now=None):
    """Everything a report needs, with the audit trail. Returns a dict (also the JSON report)."""
    store = Store(home)
    cfg = load_config(home)
    events, issues = store.load()
    now = now or now_ts()
    kept, shadowed, flagged = reconcile(events)
    start, end, basis = (None, None, "unavailable")
    if since or until:
        start, end, basis = since, until or now, "calculated"
    elif window:
        start, end, basis = window_bounds(window, now, cfg, account, events)

    def inside(e):
        d = parse_ts(e["ts"])
        return (start is None or d >= start) and (end is None or d < end)

    scoped = [e for e in kept if (not account or e["account"] == account) and (not run or e.get("run") == run) and (not session or session in (e.get("session"), e.get("parent")))]
    inwin = [e for e in scoped if inside(e)] if (start or end) else scoped
    by_acct = collections.defaultdict(list)
    for e in inwin:
        by_acct[e["account"]].append(e)
    accounts = {}
    for name in sorted(set(by_acct) | set(cfg["accounts"])):
        if account and name != account:
            continue
        a = cfg["accounts"].get(name, {})
        rows = by_acct.get(name, [])
        al = latest_allowance(events, name, "weekly", now)
        accounts[name] = dict(mechanism=a.get("mechanism") or (rows[0]["mechanism"] if rows else "unknown"), configured=name in cfg["accounts"], fee_usd_month=a.get("fee_usd_month"),
                              totals=total(rows), allowance=_allowance_view(a, al, now), by_model={m: total([e for e in rows if e["model"] == m]) for m in sorted({e["model"] for e in rows})},
                              credits=_credit_view(events, name, a, rows, now) if a.get("mechanism") == "promo" or any(e["kind"] == "credit" and e["account"] == name for e in events) else None)
    all_rows = inwin
    cov = collections.Counter()
    for e in all_rows:
        n = sum(e["tokens"].values())
        cov["routed" if e.get("via") == "taskrail" else "direct" if (e.get("session") or e.get("project")) else "unattributed"] += n
    recs = [e for e in events if e["kind"] == "reconcile"]
    last_rec = max((parse_ts(e["ts"]) for e in recs), default=None)
    quality = _data_quality(issues, shadowed, flagged, accounts, last_rec, now)
    return dict(generated=iso(now), window=dict(kind=window if not (since or until) else "custom", start=iso(start) if start else None, end=iso(end) if end else None, basis=basis),
                accounts=accounts, total=total(all_rows), coverage=dict(cov), last_reconciliation=iso(last_rec) if last_rec else None, quality=quality,
                audit=dict(events_loaded=len(events), usage_kept=len(kept), shadowed=[e["eid"] for e in shadowed], possible_duplicates=flagged, malformed_lines=len(issues["malformed"]),
                           invalid_rows=issues["invalid"], source_missing=issues["source_missing"], in_scope=len(scoped), in_window=len(inwin), sources=dict(collections.Counter(e["source"] for e in inwin))))


def _allowance_view(acct, al, now):
    if al is None:
        rep = acct.get("reported_allowance")  # a person's own statement, kept distinct from observation
        if rep:
            return dict(status="reported", used_pct_upper_bound=rep.get("used_pct_max"), note=rep.get("note", "stated by the account owner; not provider telemetry"), resets_at=None)
        return dict(status="unavailable", note="no provider telemetry for this allowance; tokens below are measured locally")
    if al["stale"]:
        return dict(status="stale", resets_at=iso(al["resets_at"]), last_observed_used_pct=al["used_pct"], observed_at=iso(al["observed_at"]),
                    note="the observed window has reset; usage in the new window has not been observed")
    return dict(status="observed", used_pct=al["used_pct"], left_pct=round(100 - al["used_pct"], 2), resets_at=iso(al["resets_at"]), resets_in_s=int((al["resets_at"] - now).total_seconds()),
                observed_at=iso(al["observed_at"]), age_s=int((now - al["observed_at"]).total_seconds()))


def _credit_view(events, name, acct, rows, now):
    """Credits are consumed over the life of the grant, so consumption always comes from ALL of the account's usage, not the report window."""
    grants = [e for e in events if e["kind"] == "credit" and e["account"] == name and e.get("type") == "grant"]
    bals = [e for e in events if e["kind"] == "credit" and e["account"] == name and e.get("type") == "balance"]
    granted = sum((g.get("usd") or 0) for g in grants)
    used = sum((e.get("promo_usd") or 0) for e in events if e["kind"] == "usage" and e["account"] == name)
    exp = min((parse_ts(g["expires"]) for g in grants if g.get("expires")), default=None)
    view = dict(granted_usd=granted or None, consumed_usd=used, expires=iso(exp) if exp else None, expired=bool(exp and exp <= now))
    if bals:
        b = max(bals, key=lambda x: parse_ts(x["ts"]))
        view.update(left_usd=b["usd"], left_quality="observed", observed_at=b["ts"])
    elif granted:
        view.update(left_usd=0.0 if view["expired"] else max(granted - used, 0), left_quality="calculated")
    if view["expired"] and granted:
        view["expired_unused_usd"] = max(granted - used, 0)
    return view


def _data_quality(issues, shadowed, flagged, accounts, last_rec, now):
    reasons = []
    if issues["malformed"]:
        reasons.append(f"{len(issues['malformed'])} malformed line(s) quarantined; totals exclude them")
    if issues["invalid"]:
        reasons.append(f"{issues['invalid']} invalid record(s) preserved in the invalid sidecar; totals exclude them")
    if issues.get("source_missing"):
        reasons.append(f"{issues['source_missing']} record(s) kept from an earlier import: the last rebuild could not find them in their source again, so they keep the old attribution and were not corrected")
    if flagged:
        reasons.append(f"{len(flagged)} receipt(s) resemble a native session total (possible double count; not removed)")
    for n, a in accounts.items():
        if a["mechanism"] == "subscription" and a["allowance"]["status"] in ("unavailable", "stale"):
            reasons.append(f"{n}: allowance {a['allowance']['status']}")
        for k, q in a["totals"]["q"].items():
            if a["totals"]["n"] and q in ("unavailable", "estimated") and k in ("ref_usd",):
                reasons.append(f"{n}: {k} {q}")
    if last_rec is None:
        reasons.append("never reconciled (run `taskrail resources ingest`)")
    elif (now - last_rec).total_seconds() > 24 * 3600:
        reasons.append("last reconciliation older than 24h")
    return dict(status="complete" if not reasons else "partial", reasons=reasons)


# ----------------------------------------------------------------------------------------------------------------------------- reporting
def _m(n):
    return f"{n / 1e6:.2f}M" if n >= 1e5 else f"{n:,}"


def _usd(v, q=None):
    if v is None:
        return "unavailable"
    s = f"${v:,.2f}"
    return s + ("*" if q in ("estimated",) else "")


def _tokens(t):
    """A token total as text: calls without a count make it a lower bound, or unknown when there is nothing else."""
    n = t.get("tokens_unreported", 0)
    return "not reported" if n and n == t["n"] else (f"at least {_m(t['processed'])} ({n} call(s) not reported)" if n else _m(t["processed"]))


def footer(rep, run_rep=None, style="compact", priority=None, auth=None):
    """Standard resource footer. Only configured/observed providers are shown; nothing is displayed for accounts that do not exist."""
    L = ["TASKRAIL RESOURCE STATUS", "-" * 50]
    if run_rep is not None:
        t = run_rep["total"]
        L += ["Current run:", f"  Processed tokens:          {_tokens(t)}  [{t['token_q']}]",
              f"  Marginal cash spend:       {_usd(_cash(run_rep), None)}", f"  API-equivalent value:      {_usd(t['ref_usd'], t['q']['ref_usd'])}  [reference only, {t['q']['ref_usd']}]", ""]
    w = rep["window"]
    L.append(f"Resources, {w['kind']} window" + (f" {w['start'][:10]} to {w['end'][:10]} ({w['basis']})" if w["start"] else " (no window available)") + ":")
    metered = promo = 0.0
    for name, a in rep["accounts"].items():
        mech = a["mechanism"]
        idle = not a["totals"]["n"] and not a["fee_usd_month"] and a["allowance"]["status"] == "unavailable" and not a.get("credits")
        if style != "detailed" and idle:
            continue  # compact view hides lanes that have no usage, no fee and no telemetry
        if mech == "subscription":
            al = a["allowance"]
            fee = f"${a['fee_usd_month']:g}/month" if a["fee_usd_month"] else "fee not configured"
            L.append(f"  {name}: {fee}")
            if auth and name in auth:
                L.append(f"    Authentication:          {auth[name]}")
            if run_rep is not None:
                ra = run_rep["accounts"].get(name)
                if ra and ra["totals"]["n"]:
                    L.append(f"    Session tokens:          {_tokens(ra['totals'])}  [{ra['totals']['token_q']}]")
            if al["status"] == "observed":
                L += [f"    Weekly allowance used:   {al['used_pct']:.1f}%  [observed {al['age_s'] // 60} min ago]", f"    Weekly allowance left:   {al['left_pct']:.1f}%", f"    Allowance resets:        {al['resets_at']}"]
            elif al["status"] == "reported":
                L += [f"    Weekly allowance used:   under {al['used_pct_upper_bound']}%  [reported by owner, not telemetry]", "    Allowance resets:        unavailable"]
            elif al["status"] == "stale":
                L += [f"    Weekly allowance:        window reset {al['resets_at']}; new-window usage not observed (last seen {al['last_observed_used_pct']:.1f}%)"]
            else:
                L += ["    Weekly allowance:        unavailable (no provider telemetry)"]
            L.append(f"    Weekly tokens:           {_tokens(a['totals'])}  [{a['totals']['token_q']}]  API-equivalent {_usd(a['totals']['ref_usd'], a['totals']['q']['ref_usd'])} (reference)")
        elif mech == "metered":
            metered += a["totals"]["usd_metered"] or 0
            L.append(f"  {name} (metered): {_usd(a['totals']['usd_metered'], a['totals']['q']['usd_metered'])}  tokens {_tokens(a['totals'])}")
        elif mech == "promo":
            c = a.get("credits") or {}
            promo += c.get("consumed_usd") or a["totals"]["promo_usd"] or 0
            L.append(f"  {name} (promo credits): used {_usd(c.get('consumed_usd'))}, left {_usd(c.get('left_usd'))} [{c.get('left_quality', 'unavailable')}]" + (f", expires {c['expires'][:10]}" if c.get("expires") else "") +
                     (" EXPIRED" if c.get("expired") else ""))
        elif mech == "free" and (a["totals"]["n"] or style == "detailed"):
            L.append(f"  {name} (free tier): tokens {_tokens(a['totals'])}")
        elif mech == "local":
            L.append(f"  {name} (local): compute {_usd(a['totals']['local_usd'], a['totals']['q']['local_usd'])}")
    L += ["", f"  Actual marginal cash:      ${metered + (rep['total']['local_usd'] or 0):,.2f}", f"  API-equivalent value:      {_usd(rep['total']['ref_usd'], rep['total']['q']['ref_usd'])}  [reference, never the objective]"]
    if priority:
        L.append(f"  Routing priority:          {' > '.join(priority)}")
    cov = rep["coverage"]
    L += ["", "Accounting coverage (tokens):", f"  TaskRail-routed usage:     {_m(cov.get('routed', 0))}", f"  Direct agent usage:        {_m(cov.get('direct', 0))}",
          f"  Unattributed usage:        {_m(cov.get('unattributed', 0))}", f"  Last reconciliation:       {rep['last_reconciliation'] or 'never'}", f"  Data quality:              {rep['quality']['status']}"]
    if style == "detailed":
        for r in rep["quality"]["reasons"]:
            L.append(f"    - {r}")
        for name, a in rep["accounts"].items():
            for m, t in a["by_model"].items():
                L.append(f"  {name} / {m}: {_m(t['processed'])} tokens, in {t['tokens']['in']:,} out {t['tokens']['out']:,} cache-read {t['tokens']['cr']:,} cache-write {t['tokens']['cw']:,}, ref {_usd(t['ref_usd'], t['q']['ref_usd'])}")
        au = rep["audit"]
        L.append(f"  Audit: {au['in_window']} records in window ({au['in_scope']} in scope, {au['usage_kept']} kept, {len(au['shadowed'])} shadowed by native records), {au['malformed_lines']} malformed, {au['invalid_rows']} invalid; sources {au['sources']}")
    L.append("-" * 50)
    return "\n".join(L)


def print_run_footer(stream=None, since=None, home=None, check_auth=False):
    """End-of-run footer. Cheap: re-ingests only the configured router ledgers (not the large transcript trees), then prints the compact report
    with 'Current run' = everything since `since`. Never raises into the caller's run."""
    stream = stream or sys.stderr
    cfg = load_config(home)
    store, prices = Store(home), load_prices(cfg, home)
    for pth in expand_paths((cfg.get("sources") or {}).get("ledgers", [])):
        try:
            store.append_new(ingest_ledger(cfg, prices, pth)[0])
        except OSError:
            pass
    auth = None
    if check_auth:
        from . import codexpro
        auth = {n: codexpro.verify((a.get("plan") or "pro"))["status"] for n, a in cfg["accounts"].items() if a.get("telemetry") == "codex_sessions" and n == "codex_pro"}
    rep = summarize(home, window="rolling7")
    if since is not None:  # ledger timestamps have 1 s resolution: a row written inside the first second of the run would otherwise sort before `since`
        since = since.replace(microsecond=0)
    run = summarize(home, window=None, since=since) if since else None
    print(footer(rep, run, "compact", cfg.get("priority"), auth), file=stream)


def _cash(rep):
    return sum((a["totals"]["usd_metered"] or 0) for a in rep["accounts"].values() if a["mechanism"] == "metered") + (rep["total"]["local_usd"] or 0)


def explain(home=None, **kw):
    """Every total back to its records: counts and id ranges per account and source, plus everything excluded and why."""
    rep = summarize(home, **kw)
    events, issues = Store(home).load()
    lines = [f"window {rep['window']}", f"loaded {len(events)} events; {len(issues['malformed'])} malformed lines and {issues['invalid']} invalid rows are excluded and preserved"]
    for name, a in rep["accounts"].items():
        t = a["totals"]
        lines.append(f"{name} [{a['mechanism']}]: {t['n']} records, processed {t['processed']:,} (in {t['tokens']['in']:,} out {t['tokens']['out']:,} cr {t['tokens']['cr']:,} cw {t['tokens']['cw']:,}), "
                     f"missing values {t['missing']}, quality {t['q']}")
    lines.append(f"shadowed by native records (excluded, listed): {rep['audit']['shadowed'][:20]}")
    lines.append(f"possible duplicates flagged (included): {rep['audit']['possible_duplicates'][:20]}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------------------------------------- economics for routing
class Economics:
    """Gives the router and the Allocator the cost structure of each lane. API-equivalent price is carried for reference only.

    Default priority (configurable, adapts to capacity): free > Codex-Pro-class prepaid subscription > other prepaid subscription > expiring promo credits > metered.
    Dynamic rules, all explained in the returned reasons:
      * a subscription with surplus (remaining share exceeds remaining-time share) rises; when it is scarce (< scarce_pct left) it drops below promo credits;
      * promo credits that expire soon rise above other subscriptions so they are not wasted;
      * metered lanes are NEVER used unless allow_metered=True (no silent fall-through), and only while the configured cash budget has room;
      * observed provider limits are respected: an exhausted lane (>= 99% used) is skipped, a stale or unavailable observation is reported, never assumed."""

    def __init__(self, home=None, now=None):
        self.home, self.now = home, now or now_ts()
        self.cfg = load_config(home)
        self.events, _ = Store(home).load()

    def lane(self, name):
        a = self.cfg["accounts"].get(name, {})
        mech = a.get("mechanism", "unknown")
        info = dict(name=name, mechanism=mech, tiers=a.get("tiers") or [], reasons=[], score=0.0, usable=True, class_rank=None)
        if a.get("require_validation"):  # a new lane carries no queued work until one small legitimate workload has succeeded
            vs = sorted((e for e in self.events if e["kind"] == "validation" and e["account"] == name), key=lambda e: parse_ts(e["ts"]))
            if not vs or not vs[-1].get("ok"):
                info.update(usable=False)
                info["reasons"].append("awaiting validation workload (`taskrail codex validate --record`)" if not vs else "last validation workload failed")
                return info
        pr = self.cfg.get("priority") or DEFAULT_PRIORITY
        keys = [f"{mech}:{name}", mech]
        info["class_rank"] = next((i for i, k in enumerate(pr) if k in keys), len(pr))
        info["score"] = -float(info["class_rank"])
        if mech == "subscription":
            al = latest_allowance(self.events, name, "weekly", self.now)
            if al and not al["stale"]:
                left = 100 - al["used_pct"]
                span = al["window_minutes"] * 60
                time_left = max((al["resets_at"] - self.now).total_seconds(), 0) / span
                if left <= 1:
                    info.update(usable=False); info["reasons"].append(f"allowance exhausted ({al['used_pct']:.0f}% used, resets {iso(al['resets_at'])})")
                elif left / 100 > time_left * 1.3 and time_left < 0.5:
                    info["score"] += 1.5; info["reasons"].append(f"perishable surplus: {left:.0f}% left with {time_left * 100:.0f}% of the window remaining")
                elif left < float(a.get("scarce_pct", 15)):
                    info["score"] -= 2.5; info["reasons"].append(f"scarce: {left:.0f}% left; opportunity cost high")
                else:
                    info["reasons"].append(f"{left:.0f}% left, {time_left * 100:.0f}% of window remaining")
            else:
                info["reasons"].append("allowance telemetry unavailable or stale; priority by class only")
        elif mech == "promo":
            cv = _credit_view(self.events, name, a, [], self.now)
            exp = parse_ts(cv.get("expires"))
            if cv.get("expired") or (cv.get("left_usd") is not None and cv["left_usd"] <= 0):
                info.update(usable=False); info["reasons"].append("credits expired or spent")
            elif exp and (exp - self.now).days <= int(a.get("expiring_days", 14)):
                info["score"] += 2.0; info["reasons"].append(f"credits expire {cv['expires'][:10]}; use before they are lost")
        elif mech == "metered":
            info["reasons"].append("metered: cash cost; requires allow_metered")
        return info

    def rank(self, candidates, *, tier=None, allow_metered=False, cash_left_usd=None):
        """-> (ordered usable lanes, refused [(name, reason)]). Never returns a metered lane unless explicitly allowed."""
        ok, refused = [], []
        for n in candidates:
            l = self.lane(n)
            if tier and l["tiers"] and tier not in l["tiers"]:
                refused.append((n, f"does not serve tier {tier}"))
            elif not l["usable"]:
                refused.append((n, "; ".join(l["reasons"])))
            elif l["mechanism"] == "metered" and not allow_metered:
                refused.append((n, "metered lane refused: allow_metered not set (no silent fall-through to paid billing)"))
            elif l["mechanism"] == "metered" and cash_left_usd is not None and cash_left_usd <= 0:
                refused.append((n, "cash budget exhausted"))
            else:
                ok.append(l)
        ok.sort(key=lambda l: -l["score"])
        return ok, refused


def apply_economics(cfg, names, skipped, tier):
    """Reorder/filter router candidates with Economics. Lanes absent from resources.json keep the policy author's order and come first (an explicit choice);
    configured lanes follow in economic order. Metered lanes need cfg['allow_metered']. Returns (names, skipped)."""
    econ = Economics(cfg.get("resources_home"))
    known = [n for n in names if n in econ.cfg["accounts"]]
    unknown = [n for n in names if n not in econ.cfg["accounts"]]
    ok, refused = econ.rank(known, tier=tier, allow_metered=bool(cfg.get("allow_metered")))
    return unknown + [l["name"] for l in ok], list(skipped) + refused


# ----------------------------------------------------------------------------------------------------------------------------- CLI
def expand_paths(paths):
    """Source entries may be globs (e.g. one private ledger per experiment). A pattern that matches nothing is simply empty; a literal missing path is kept so it is reported."""
    out = []
    for p in paths:
        p = os.path.expanduser(p)
        hits = sorted(glob.glob(p, recursive=True)) if any(c in p for c in "*?[") else [p]
        out.extend(hits)
    return out


def _ingest_all(a):
    home = a.home
    cfg, store = load_config(home), Store(home)
    if a.rebuild and a.since:
        raise SystemExit("taskrail resources: --rebuild reads every source again and cannot be combined with --since")
    known = store._existing_ids() if a.rebuild else None
    prices = load_prices(cfg, home)
    since = parse_ts(a.since) if a.since else None
    batches, notes = [], []
    srcs = (cfg.get("sources") or {})
    if a.claude is not None or srcs.get("claude"):
        batches.append(("claude", ingest_claude(cfg, prices, a.claude or srcs.get("claude"), a.claude_account, since)))
    if a.codex is not None or srcs.get("codex"):
        batches.append(("codex", ingest_codex(cfg, prices, a.codex or srcs.get("codex"), since)))
    for p in expand_paths((a.ledger or []) + srcs.get("ledgers", [])):
        rows, bad = ingest_ledger(cfg, prices, p)
        batches.append((f"ledger:{p}", rows))
        if bad:
            notes.append(f"{p}: {len(bad)} malformed line(s) left untouched in the source ledger and NOT counted")
    for p in expand_paths((a.contextclaw or []) + srcs.get("contextclaw", [])):
        from .openclaw import ingest_contextclaw  # optional adapter: imported only when asked for
        rows, bad = ingest_contextclaw(cfg, prices, p)
        batches.append((f"contextclaw:{p}", rows))
        if bad:
            notes.append(f"{p}: {len(bad)} malformed line(s) left untouched in the source ledger and NOT counted")
    for d in (a.receipts or []) + srcs.get("receipts", []):
        batches.append((f"receipts:{d}", ingest_receipts(cfg, prices, os.path.expanduser(d))))
    for name in ("codex", "claude"):
        root = getattr(a, name) or srcs.get(name)
        packed = len(glob.glob(os.path.join(glob.escape(os.path.expanduser(root)), "**", "*.jsonl.zst"), recursive=True)) if root else 0
        if packed:
            notes.append(f"{name}: {packed} compressed session file(s) (.jsonl.zst) cannot be read and are NOT counted, except for records imported before they were compressed")
    real = store
    if a.rebuild:  # derive everything into a side file first; the store itself is replaced in one step at the end
        store = Store(home)
        real.home.mkdir(parents=True, exist_ok=True)
        fd, side = tempfile.mkstemp(prefix="resources.jsonl.rebuild-", dir=real.home)  # always a new file: never the leftover of a killed rebuild
        os.close(fd)
        store.path = pathlib.Path(side)
    res = {}
    for name, rows in batches:
        res[name] = dict(read=len(rows), **store.append_new(rows))
    store.append_new([{"schema": SCHEMA, "eid": eid_of("reconcile", time.time_ns()), "kind": "reconcile", "ts": iso(now_ts()), "results": res}])
    if a.rebuild:
        print(json.dumps(dict(rebuild=real.archive_derived(store.path, known))))
        for p in (store.path, f"{store.path}.lock"):
            os.unlink(p)
    print(json.dumps(dict(ingested=res, notes=notes), indent=1))


def main(argv=None):
    boundary.printable_output()
    try:
        return _main(argv)
    except PermissionError as e:  # a read-only or foreign-owned home is an environment problem, not a crash
        print(f"taskrail resources: cannot write under the TaskRail home ({e.filename or e}): {e.strerror or e}. Set TASKRAIL_HOME or fix the permissions.", file=sys.stderr)
        return 2


def _main(argv=None):
    ap = argparse.ArgumentParser(prog="taskrail resources", description="Unified resource ledger: subscription, metered, promo, free and local intelligence.")
    ap.add_argument("--home", help="TaskRail home (default ~/.taskrail or $TASKRAIL_HOME)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("ingest", help="Idempotently ingest native transcripts, router ledgers and receipts, then reconcile.")
    s.add_argument("--claude", nargs="?", const="~/.claude/projects"); s.add_argument("--claude-account", default="claude_code")
    s.add_argument("--codex", nargs="?", const="~/.codex/sessions"); s.add_argument("--ledger", action="append"); s.add_argument("--receipts", action="append"); s.add_argument("--contextclaw", action="append", help="OpenClaw ContextClaw ledger (read-only; receipts only)"); s.add_argument("--since")
    s.add_argument("--rebuild", action="store_true", help="archive the store and re-derive automatic records (manual observations, credits and records whose source is gone are kept)")
    s.set_defaults(fn=_ingest_all)
    s = sub.add_parser("report", help="Resource report: footer | detailed | json.")
    s.add_argument("--format", choices=("footer", "compact", "detailed", "json"), default="footer")
    s.add_argument("--window", choices=("provider", "calendar", "rolling7", "billing", "day"), default="rolling7")
    s.add_argument("--account"); s.add_argument("--run"); s.add_argument("--session"); s.add_argument("--since"); s.add_argument("--until")
    s.add_argument("--check-auth", action="store_true", help="ask the Codex CLI for its login state (no credentials are read)")
    s.set_defaults(fn=_report)
    s = sub.add_parser("explain", help="Auditable breakdown of every total.")
    s.add_argument("--window", default="rolling7"); s.add_argument("--account"); s.set_defaults(fn=lambda a: print(explain(a.home, window=a.window, account=a.account)))
    s = sub.add_parser("observe", help="Record an allowance observation (provider telemetry you read, or an owner statement with --reported).")
    s.add_argument("--account", required=True); s.add_argument("--used-pct", type=float, required=True); s.add_argument("--resets-at", required=True)
    s.add_argument("--window-minutes", type=int, default=10080); s.add_argument("--reported", action="store_true"); s.set_defaults(fn=_observe)
    s = sub.add_parser("credit", help="Record a promotional credit grant or a balance observation.")
    s.add_argument("--account", required=True); s.add_argument("--grant-usd", type=float); s.add_argument("--balance-usd", type=float); s.add_argument("--expires"); s.set_defaults(fn=_credit)
    s = sub.add_parser("priority", help="Show the economic routing order for the lanes in the config.")
    s.add_argument("--tier"); s.add_argument("--allow-metered", action="store_true"); s.add_argument("--lanes", nargs="*"); s.set_defaults(fn=_priority)
    a = ap.parse_args(argv)
    return a.fn(a) or 0


def _report(a):
    kw = dict(window=a.window, account=a.account, run=a.run, session=a.session, since=parse_ts(a.since) if a.since else None, until=parse_ts(a.until) if a.until else None)
    rep = summarize(a.home, **kw)
    if a.format == "json":
        print(json.dumps(rep, indent=1, default=str))
        return
    run_rep = summarize(a.home, window=None, run=a.run, session=a.session, since=kw["since"], until=kw["until"]) if (a.run or a.session or a.since) else None
    auth = None
    if a.check_auth:
        from . import codexpro
        cfg = load_config(a.home)
        auth = {n: codexpro.verify(acc.get("plan") or "pro")["status"] for n, acc in cfg["accounts"].items() if acc.get("telemetry") == "codex_sessions" and n == "codex_pro"}
    print(footer(rep, run_rep, "detailed" if a.format == "detailed" else "compact", load_config(a.home).get("priority"), auth))


def _observe(a):
    r = {"schema": SCHEMA, "eid": eid_of("allow", "manual", a.account, a.resets_at, a.used_pct, time.time_ns()), "kind": "allowance", "ts": iso(now_ts()), "account": a.account, "source": "manual",
         "window": "weekly" if a.window_minutes == 10080 else f"{a.window_minutes}m", "window_minutes": a.window_minutes, "used_pct": a.used_pct, "resets_at": iso(parse_ts(a.resets_at)) if parse_ts(a.resets_at) else a.resets_at,
         "quality": "reported" if a.reported else "observed"}
    print(json.dumps(Store(a.home).append_new([r])))


def _credit(a):
    rows = []
    if a.grant_usd is not None:
        rows.append({"schema": SCHEMA, "eid": eid_of("credit", "grant", a.account, a.grant_usd, a.expires), "kind": "credit", "type": "grant", "ts": iso(now_ts()), "account": a.account, "usd": a.grant_usd, "expires": a.expires})
    if a.balance_usd is not None:
        rows.append({"schema": SCHEMA, "eid": eid_of("credit", "balance", a.account, a.balance_usd, time.time_ns()), "kind": "credit", "type": "balance", "ts": iso(now_ts()), "account": a.account, "usd": a.balance_usd, "expires": a.expires})
    print(json.dumps(Store(a.home).append_new(rows)))


def _priority(a):
    econ = Economics(a.home)
    lanes = a.lanes or list(econ.cfg["accounts"])
    ok, refused = econ.rank(lanes, tier=a.tier, allow_metered=a.allow_metered)
    for l in ok:
        print(f"{l['name']:20s} {l['mechanism']:13s} score {l['score']:+.1f}  {'; '.join(l['reasons'])}")
    for n, why in refused:
        print(f"{n:20s} REFUSED  {why}")


if __name__ == "__main__":
    sys.exit(main())
