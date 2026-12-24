"""Account pools: several logins of one provider, rotated safely.

Config:
  "pools": {"gemini": ["agy_box1", "agy_box2"]}     a pool is an ordered group of accounts
  "policy": {"cheap": ["free", "gemini", "zcode"]}   a policy entry may name a pool; it expands in place

Order inside a pool (no explicit order needed): accounts not in cooldown first, then least recently used
first, then config order. An account that hits a rate or quota limit goes into cooldown and is skipped until
it expires; the next call uses the next account. State lives in route_state.json next to the config, written
under the same cross-process lock as the ledgers. It holds only names, timestamps and counters, never
credentials. Vendor tokens stay with each vendor CLI; TaskRail never stores or handles them.

Not implemented (stated plainly): per-session pinning to keep provider caches warm. Each call is routed on its own.
"""
from __future__ import annotations

import json, os, pathlib, re, time

from .ledgerio import file_lock

# stderr/stdout of a CLI that means "this login is out of quota or rate limited right now"
LIMIT_HINT = re.compile(r"rate.?limit|quota|usage limit|too many requests|\b429\b|resource.?exhausted|"
                        r"limit (reached|exceeded)|try again (later|in)", re.I)
# output that means "this login is not valid" (not a quota problem). The ONE list; routing and onboard use it.
AUTH_HINT = re.compile(r"project_token_login_failed|not logged in|login required|\b401\b|unauthori[sz]ed|"
                       r"invalid[ _]?(api[ _]?key|token|credentials)|authentication (failed|error|required)", re.I)
# start-up noise from OTHER tools that a CLI prints on every run (e.g. a user-configured MCP server that needs sign-in).
# It must never decide whether this lane's own login is valid (Lean benchmark regression handoff, 2026-12-21, items 1-2).
AUTH_NOISE = re.compile(r"rmcp::|codex_mcp|mcp_startup|skills_extension|AuthRequired\(AuthRequiredError|mcp server|mcp client", re.I)
RESET_AT = re.compile(r"try again at (\d{1,2}):(\d{2})\s*([AP]M)?", re.I)
AUTH_REPROBE_S = 6 * 3600  # an auth-failed lane is tried once more after this long, instead of being locked out forever
DEFAULT_COOLDOWN_S = 3600
MAX_COOLDOWN_S = 6 * 3600


def _path(home):
    return pathlib.Path(home) / "route_state.json"


def load(home):
    try:
        d = json.loads(_path(home).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("accounts"), dict) else {"accounts": {}}
    except (OSError, ValueError):
        return {"accounts": {}}


def _update(home, name, fn):
    p = _path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(p):
        st = load(home)
        fn(st["accounts"].setdefault(name, {}))
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, p)


def now_s():
    return time.time()


def mark_used(home, name):
    _update(home, name, lambda s: s.update(lastUsed=now_s()))


def mark_ok(home, name):
    """A real run succeeded: clears cooldown and any auth failure, and records the lane as verified."""
    _update(home, name, lambda s: s.update(failures=0, cooldownUntil=0, reason="", authFailed=False, authReason="", lastOk=now_s()))


def mark_auth_failed(home, name, reason):
    _update(home, name, lambda s: s.update(authFailed=True, authReason=reason[:200], authFailedAt=now_s(), lastOk=0))


def auth_failed(state, name, at=None):
    """True while the lane is marked auth-failed and the re-probe interval has not passed (one retry, then re-marked if it fails)."""
    s = state["accounts"].get(name, {})
    if not s.get("authFailed"):
        return False
    return ((at if at is not None else now_s()) - float(s.get("authFailedAt", 0))) < AUTH_REPROBE_S


def auth_lines(text):
    """Lines that look like THIS lane's own auth failure (start-up noise from other tools removed)."""
    return [l for l in (text or "").splitlines() if AUTH_HINT.search(l) and not AUTH_NOISE.search(l)]


def reset_after_s(text, at=None):
    """Seconds until a 'try again at 4:03 AM' reset time (local clock), or None."""
    m = RESET_AT.search(text or "")
    if not m:
        return None
    import datetime as _dt
    h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").upper()
    if ap == "PM" and h < 12:
        h += 12
    if ap == "AM" and h == 12:
        h = 0
    now = _dt.datetime.fromtimestamp(at if at is not None else now_s())
    t = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
    if t <= now:
        t += _dt.timedelta(days=1)
    return (t - now).total_seconds()


def verified(state, name):
    return float(state["accounts"].get(name, {}).get("lastOk", 0)) > 0 and not auth_failed(state, name)


AUTH_TAIL_LINES = 15


def auth_scope(err, out, tail=AUTH_TAIL_LINES):
    """The text an auth decision may look at: all of stderr plus only the last `tail` lines of stdout. A CLI reports its own
    login failure at the end of its output; a 401 earlier in stdout is usually the task's own work (issue #4 item 4)."""
    return (err or "") + "\n" + "\n".join((out or "").splitlines()[-tail:])


def looks_auth_failure(rc, text):
    """A usage limit is never an auth failure, and other tools' start-up warnings never count."""
    return rc != 0 and not LIMIT_HINT.search(text or "") and bool(auth_lines(text))


def mark_limited(home, name, reason, base=DEFAULT_COOLDOWN_S, until_s=None):
    """Cooldown doubles with consecutive failures (capped), like a backoff. until_s: provider-stated reset, when known."""
    def f(s):
        n = int(s.get("failures", 0)) + 1
        wait = min(until_s, MAX_COOLDOWN_S) if until_s else min(base * 2 ** (n - 1), MAX_COOLDOWN_S)
        s.update(failures=n, cooldownUntil=now_s() + wait, reason=reason[:200])
    _update(home, name, f)


def cooling(state, name, at=None):
    s = state["accounts"].get(name, {})
    return float(s.get("cooldownUntil", 0)) > (at if at is not None else now_s())


def order(names, state, at=None):
    """Not-cooling first, then least recently used, then the given order."""
    at = now_s() if at is None else at
    idx = {n: i for i, n in enumerate(names)}
    return sorted(names, key=lambda n: (cooling(state, n, at),
                                        float(state["accounts"].get(n, {}).get("lastUsed", 0)), idx[n]))


def expand(cfg, entries, state):
    """Replace pool names by their members in rotation order; plain account names pass through."""
    out = []
    for e in entries:
        pool = (cfg.get("pools") or {}).get(e)
        out.extend(order(list(pool), state) if pool is not None and e not in (cfg.get("accounts") or {}) else [e])
    return out


def looks_limited(rc, text):
    return rc != 0 and bool(LIMIT_HINT.search(text or ""))


def describe(state, name):
    s = state["accounts"].get(name, {})
    if cooling(state, name):
        left = int(float(s["cooldownUntil"]) - now_s())
        return f"cooling down {left // 60} min ({s.get('reason', '')})"
    return ""
