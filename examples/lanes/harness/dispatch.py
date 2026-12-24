"""TaskRail worker dispatch with reserved budgets and a deterministic delegation policy. Standard library only.

Budget semantics (what is hard and what is not):
  * ADMISSION is hard. Before a worker starts, `Budget.admit` atomically reserves cap + headroom tokens against the
    global limit (taskrail.ledgerdb.reserve, one BEGIN IMMEDIATE transaction). Concurrent workers cannot together
    reserve more than the limit; a worker that does not fit is refused before it spends anything.
  * The per-worker CAP is enforced by stopping the run (SIGTERM cancels the OpenClaw run) as soon as recorded usage
    reaches it. Usage is recorded after each inference call, and a call already sent to the provider cannot be
    recalled, so a worker can exceed its cap by the calls in flight. The reservation includes `headroom` for that
    (default: two calls at the agent's context cap), so the GLOBAL limit holds as long as no single call exceeds the
    context cap that the headroom assumes. The cap itself is therefore a soft limit; the reservation is the hard one.
  * Settlement records measured usage (also for cancelled, interrupted or failed workers) and releases the unused part.
    Usage that cannot be read is never booked as zero: the whole reservation stays charged, marked as an estimate.
  * A controller that is killed settles nothing itself. Its reservations name its process and the worker's; once both
    have ended, `Budget.reconcile` settles them (at the start of a run, on stop, or by command).
"""
from __future__ import annotations

import json, os, signal, sqlite3, subprocess, sys, threading, time

sys.path.insert(0, os.environ.get("TASKRAIL_SRC", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")))
from taskrail import ledgerdb  # noqa: E402

LAST_RECORD_S = 3   # after a worker ended: time for its last usage record to land
HELD_OPEN_S = 10    # after a worker was killed: how long something it started may keep its output open


class Budget:
    def __init__(self, path, account, limit_tokens, headroom_tokens):
        self.path, self.account, self.limit, self.headroom = path, account, limit_tokens, headroom_tokens
        ledgerdb.connect(path).close()

    def admit(self, worker, cap_tokens, owned=True):
        """Reserve cap + headroom. Returns reservation id; raises OverflowError if the global limit would be exceeded.
        owned=False: the reservation outlives this process (the orchestrator's allowance)."""
        db = ledgerdb.connect(self.path)
        try:
            return ledgerdb.reserve(db, self.account, cap_tokens + self.headroom, self.limit, label=worker, owned=owned)
        finally:
            db.close()

    def admit_wait(self, worker, cap_tokens, poll_s=5.0, max_wait_s=7200, stop=lambda: False):
        """Admission queue: if the reservation does not fit, wait while OTHER reservations are still active (their
        settlement may free capacity) and try again. Refuse (OverflowError) only when no other WORKER is active, i.e.
        the run limit is genuinely exhausted, or after max_wait_s. The orchestrator's allowance does not count: it is
        settled only after the run, so waiting for it would never end."""
        t0 = time.time()
        while True:
            if stop():
                raise OverflowError("cancelled while waiting for capacity")
            try:
                return self.admit(worker, cap_tokens)
            except OverflowError:
                self.reconcile()   # a dead owner will never settle: do not wait for it
                if self.active(exclude="orchestrator") == 0:
                    return self.admit(worker, cap_tokens)  # the last one may have settled after the first try
                if time.time() - t0 > max_wait_s:
                    raise
                time.sleep(poll_s)

    def outstanding_reserved(self):
        """Tokens held by reservations that are not settled."""
        db = ledgerdb.connect(self.path)
        try:
            return db.execute("""SELECT COALESCE(SUM(usd), 0) FROM events e WHERE account = ? AND kind = 'reservation' AND NOT EXISTS
                                 (SELECT 1 FROM events s WHERE s.rid = e.rid AND s.kind = 'settle')""", (self.account,)).fetchone()[0]
        finally:
            db.close()

    def active(self, exclude=None):
        """Reservations not yet settled (without those labelled `exclude`)."""
        db = ledgerdb.connect(self.path)
        try:
            return db.execute("""SELECT COUNT(*) FROM events e WHERE account = ? AND kind = 'reservation' AND NOT EXISTS
                                 (SELECT 1 FROM events s WHERE s.rid = e.rid AND s.kind = 'settle')
                                 AND COALESCE(label, '') != ?""", (self.account, exclude or "\0")).fetchone()[0]
        finally:
            db.close()

    def settle(self, rid, used_tokens, error=None):
        db = ledgerdb.connect(self.path)
        try:
            ledgerdb.settle(db, rid, used_tokens, error=error)
        finally:
            db.close()

    def _ledger(self, fn, *a, **k):
        db = ledgerdb.connect(self.path)
        try:
            return fn(db, *a, **k)
        finally:
            db.close()

    def attach(self, rid, pid):
        self._ledger(ledgerdb.attach, rid, pid)

    def settle_unknown(self, rid, error=None, at_least=0):
        """Usage unreadable: the whole reservation stays charged as an estimate, or more if more was seen. Returns the charged tokens."""
        return self._ledger(ledgerdb.settle_unknown, rid, error=error, at_least=at_least)

    def reconcile(self, usage=None, ownerless=False):
        return self._ledger(ledgerdb.reconcile, self.account, usage, ownerless)

    def sessions(self):
        return self._ledger(ledgerdb.sessions, self.account)

    def summary(self):
        return {k: int(v) for k, v in self._ledger(ledgerdb.summary, self.account).items()}

    def committed(self):
        db = ledgerdb.connect(self.path)
        try:
            return ledgerdb.outstanding(db, self.account)
        finally:
            db.close()


def session_calls(agent_db, session_ids, since_ms=0):
    """Per-call provider usage recorded by OpenClaw's built-in runtime (assistant messages with usage)."""
    if not os.path.exists(agent_db):
        return []
    db = sqlite3.connect(f"file:{agent_db}?mode=ro", uri=True, timeout=5)
    try:
        q = ",".join("?" * len(session_ids))
        rows = db.execute(f"SELECT session_id, event_json, created_at FROM transcript_events WHERE message_role='assistant' "
                          f"AND session_id IN ({q}) AND created_at >= ? ORDER BY created_at", (*session_ids, since_ms)).fetchall()
    finally:
        db.close()
    out = []
    for sid, ev, ts in rows:
        try:
            u = json.loads(ev)["message"].get("usage") or {}
        except (ValueError, KeyError, TypeError):
            continue
        if not u:
            continue
        out.append({"session": sid, "ts": ts / 1000, "fresh": u.get("input", 0), "cached": u.get("cacheRead", 0),
                    "cache_write": u.get("cacheWrite", 0), "cache_telemetry": (u.get("cacheTelemetry") or {}).get("state"),
                    "output": u.get("output", 0), "reasoning": u.get("reasoningTokens", 0), "total": u.get("totalTokens", 0),
                    "prompt": (u.get("contextUsage") or {}).get("promptTokens"), "model_cost_usd": (u.get("cost") or {}).get("total")})
    return out


class Measured(int):
    """A count taken from the provider's own record of the turn. Only such a count may say 0; a plain 0 means that nothing was found."""


def run_worker(cmd, env, usage_fn, cap_tokens, budget, rid, poll_s=2.0, timeout_s=3600, cwd=None, kill_grace_s=60,
               stop=lambda: False, on_start=None, quiet=None):
    """Run one OpenClaw turn; SIGTERM it when usage_fn() reaches cap_tokens, at the timeout, or when stop() is true.
    Always settles the reservation: with the measured use, or in full as an estimate if the last reading failed.

    usage_fn() returns provider-recorded tokens used so far by this worker (it is only as live as its source: Codex
    rollouts record every inference call; OpenClaw's transcript records a Codex-harness turn only when it ends). An
    error, None or 0 from it means "not readable": a worker that ran is never booked as free. The exception is Measured(0)
    after a worker that ended by itself without an error: the provider's record itself says 0.

    quiet(killed) is asked after a worker that did not end normally: how did its turn end at the service behind it? "complete" means the
    service itself recorded the end, and only then is a reading final. Anything else leaves the charge an estimate; an empty answer
    means that the turn may still go on. The reservation is held meanwhile."""
    t0 = time.time()
    used, readable, stopped, err, out, p, term_at, pending = 0, False, False, None, "", None, None, False
    state = "complete"

    def read():
        nonlocal used, readable
        try:
            n = usage_fn()
            readable = n is not None and (0 < n < float("inf") or n == 0 and isinstance(n, Measured))
        except Exception:  # noqa: BLE001  (a reader that fails must not end the supervision of the worker)
            readable = False
        if readable:
            used = max(used, n)

    def settle():
        if p is None:                      # it never started
            budget.settle(rid, 0, error=err)
            return 0, False
        if readable and not pending and (used or not (err or stopped or p.returncode)):
            budget.settle(rid, used, error=err or ("stopped at cap" if stopped else None))
            return used, False
        return int(budget.settle_unknown(rid, error=f"{err or 'ended'}; use not known, at least {used}", at_least=used)), True

    try:
        p = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding="utf-8", errors="replace")   # one odd byte must not cost the whole result
        budget.attach(rid, p.pid)
        if on_start:
            on_start(p.pid)
        buf = {}

        def collect():
            try:
                buf["out"] = p.communicate()
            except Exception as e:  # noqa: BLE001
                buf["error"] = f"output unreadable: {type(e).__name__}"
        th = threading.Thread(target=collect, daemon=True)
        th.start()
        while th.is_alive():
            th.join(poll_s)
            read()
            if term_at is None:
                stopped = used >= cap_tokens
                err = None if stopped else "timeout" if time.time() - t0 > timeout_s else "cancelled" if stop() else None
                if (stopped or err) and th.is_alive():
                    p.send_signal(signal.SIGTERM)
                    term_at = time.time()
            elif time.time() - term_at > kill_grace_s:   # it ignored the signal
                p.kill()
                if time.time() - term_at > kill_grace_s + HELD_OPEN_S:
                    pending = True                       # it is dead, but something it started keeps its output open and may
                    break                                # still spend: no reading is final
        out = (buf.get("out") or ("", ""))[0]
        p.wait(timeout=10)
        if stop() and p.returncode and not stopped and not err:
            err = "cancelled"                            # the signal reached the worker before it reached this loop
        ended = time.time()
        if quiet and (err or stopped or p.returncode):
            state = quiet(bool(err or stopped))
            pending = pending or state != "complete"
        err = err or buf.get("error")
        time.sleep(LAST_RECORD_S)
        read()
    except BaseException as e:  # noqa: BLE001  (interrupted dispatcher: end the worker, settle what was measured, re-raise)
        err = f"interrupted: {type(e).__name__}"
        if p is not None:
            try:
                p.terminate()
                p.wait(timeout=min(kill_grace_s, 10))
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
                p.wait(timeout=10)
            pending = pending or quiet is not None       # no time to wait for the service
            time.sleep(LAST_RECORD_S)
            read()
        settle()
        raise
    charged, estimated = settle()
    return {"used": charged, "estimated": estimated, "stopped_at_cap": stopped, "error": err, "stdout": out, "rc": p.returncode,
            "seconds": round(ended - t0, 1), "quiet": bool(state)}


# ---------------- adaptive delegation policy ----------------
# Measured on the maintenance benchmark (examples/finops_bench/RESULTS.md): a fresh worker session pays ~5,300 uncached
# prompt tokens on its first call; a session's context then grows by what its work reads and prints.
SESSION_OVERHEAD = 5300


def plan_delegation(items, overhead=SESSION_OVERHEAD, parallel_value=0.0):
    """items: [{"id", "est_context_tokens", "est_calls", "independent": bool}] -> {"mode": "single"|"delegate", ...}.

    In one shared session, each item's context is carried by every later call of the session, so item i costs about
    est_context_i * (calls after i). Delegating an item instead costs a fresh session: overhead (uncached) plus
    overhead * est_calls (cached prefix re-read). Delegate an item only if the carried context it saves exceeds what
    its own session costs; delegation also needs the item to be independent. Deterministic; no inference."""
    calls_after, decisions = sum(i["est_calls"] for i in items), []
    for it in items:
        calls_after -= it["est_calls"]
        carried = it["est_context_tokens"] * calls_after          # cost of keeping this item's context in a shared session
        own = overhead + overhead * 0.1 * it["est_calls"]          # fresh session: uncached prefix + cached re-reads (~10x cheaper)
        delegate = it.get("independent", False) and carried + parallel_value > own
        decisions.append({"id": it["id"], "carried_if_shared": carried, "own_session_cost": round(own), "delegate": delegate})
    mode = "delegate" if sum(d["delegate"] for d in decisions) >= 2 else "single"
    return {"mode": mode, "items": decisions}
