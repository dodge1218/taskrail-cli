"""The usage file of one worker run (TASKRAIL_USAGE_FILE): how workers write it and how TaskRail reads it. Standard library only.

A run is in exactly one state, and none of them is ever shown as another:
  measured     a believable token count; 0 is a count like any other ("this run used no model tokens")
  partial      a count that is known to be too low: something was started whose usage never arrived
  unreported   nothing was reported; the use is unknown, it is not 0
  malformed    a report that cannot be true

One run may start several model workers (a retry loop, an escalation, a tool call of another worker). They share the file, so each one ADDS
what it used under a lock; nobody overwrites. While usage is outstanding a marker "<file>.open-*" exists. It is removed when the count has arrived,
so a worker that is killed, or whose provider gave no count, leaves it behind. When the run has a token limit, the marker holds the number of
tokens reserved for that worker: `admit` checks and reserves under the lock, so workers that start together cannot each get the whole rest.
"""
from __future__ import annotations

import json, os, pathlib, re, time, uuid

CHILD_RESULT = "TASKRAIL_CHILD_RESULT"  # a file in which usage_wrap tells the router that started it: "nothing" (its worker never started), or which counts are complete ("tokens", "tokens usd")
HOLDS = "TASKRAIL_USAGE_HOLDS"  # the marks of the workers this process works for: what it uses comes out of their reservation
RUN_DIR = re.compile(r"run-\d{16,}(-[0-9a-f]{8})?")  # the folder of a run: the time in nanoseconds and, in newer versions, a random part (two machines can share a time)


def _file_lock(path):
    try:
        from .ledgerio import file_lock
    except ImportError:  # loaded by path from usage_wrap.py run as a script
        import importlib.util
        spec = importlib.util.spec_from_file_location("_taskrail_ledgerio", pathlib.Path(__file__).with_name("ledgerio.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        file_lock = mod.file_lock
    return file_lock(path)


def load(path):
    """The JSON value in the file. Accepts the byte order marks that PowerShell's `>` and `Out-File` write."""
    raw = pathlib.Path(path).read_bytes()
    return json.loads(raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"))


def problem(n):
    """Why `n` cannot be a token count, or None."""
    if isinstance(n, bool) or not isinstance(n, (int, float)) or n != n or n in (float("inf"), float("-inf")):
        return "`tokens` is not a number"
    if n < 0:
        return "`tokens` is negative"
    if n != int(n):
        return "`tokens` is not a whole number"
    return "`tokens` is impossibly large" if n > 10**15 else None


def tokens_in(path):
    """(tokens, None) for a believable report, (None, why) for one that must not be counted as written."""
    try:
        data = load(path)
    except (OSError, ValueError, RecursionError) as exc:
        return None, f"not readable JSON ({type(exc).__name__})"
    if not isinstance(data, dict) or "tokens" not in data:
        return None, "no `tokens` field"
    why = problem(data["tokens"])
    return (None, why) if why else (int(data["tokens"]), None)


def _marks(path):
    p = pathlib.Path(path)
    return [x for x in p.parent.iterdir() if x.name.startswith(p.name + ".open-")]


def _held(mark):
    """The tokens reserved in a mark (below 0: more was used); None when the mark is gone or reserves nothing."""
    try:
        return int(mark.read_text(encoding="ascii"))
    except (FileNotFoundError, ValueError):
        return None


def outstanding(path):
    try:
        return bool(_marks(path))
    except OSError:
        return False


def read(path, stopped=False):
    """What one run reported: {"status", "tokens", "problem"}. `stopped`: the run was cut off, so whatever it reported is a lower bound."""
    low = stopped or outstanding(path)
    if not pathlib.Path(path).exists():
        return {"status": "unreported", "tokens": None, "problem": None}
    n, why = tokens_in(path)
    if why:
        return {"status": "malformed", "tokens": None, "problem": why}
    if low and n == 0:
        return {"status": "unreported", "tokens": None, "problem": None}
    return {"status": "partial" if low else "measured", "tokens": n, "problem": None}


def tidy(path):
    """Remove the lock file of a run that has ended. The marks stay: they are the evidence that a count is missing."""
    try:
        pathlib.Path(str(path) + ".lock").unlink(missing_ok=True)
    except OSError:
        pass


class Reporter:
    """One worker's writer. `report` takes this worker's running totals; `begin`/`done` bracket work whose usage is still to come."""
    WHAT, SHOW = "task token budget", str  # money.Reporter counts micro-dollars with the same rules

    def __init__(self, path):
        self.path = pathlib.Path(path) if path else None
        self.last: dict = {}
        self.lost = False  # some usage will never arrive: the marker stays
        self.lost_hold = 0  # tokens reserved for use that will never be known
        self.parent = None  # the mark of the worker that started this one, when tokens are reserved for it
        self.marker = self.path.with_name(f"{self.path.name}.open-{uuid.uuid4().hex[:12]}") if path else None

    def begin(self):
        if self.path:
            self.marker.touch()

    def admit(self, limit, need=None):
        """Before work starts: reserve `need` tokens (None: all that are left) of the run's `limit`, in one step with the check.
        Returns the reserved number, None without a limit. Raises OverflowError when they are not free."""
        if limit is None or not self.path:
            self.begin()
            return need if limit is None else min(need or limit, limit)
        with _file_lock(self.path) as ours:
            if not ours:
                raise OverflowError(f"{self.WHAT}: the usage file of this run is locked; nothing was started")
            used, why = tokens_in(self.path) if self.path.exists() else (0, None)
            mine = _held(self.marker) or 0
            held = sum(max(0, _held(m) or 0) for m in _marks(self.path) if m != self.marker) + max(0, mine)
            free = 0 if why else limit - used - held
            above = [self.path.with_name(n) for n in os.environ.get(HOLDS, "").split() if n.startswith(self.path.name + ".open-")]
            self.parent = next((m for m in reversed(above) if _held(m) is not None), None)
            if self.parent:  # this worker lives on the reservation of the one that started it, and on nothing else
                room = max(0, _held(self.parent) or 0)
                free = min(free + room, room)
            if free < (need or 1):
                show = self.SHOW
                raise OverflowError(f"{self.WHAT}: {why or f'{show(used)} used and {show(held)} reserved'} in this run, {show(need) if need else 'some'} needed, cap {show(limit)}")
            take = need or free
            self._keep(mine + take)
            if self.parent:  # in this order: a crash in between reserves too much, never too little
                self._keep(_held(self.parent) - take, self.parent)
        return take

    def _keep(self, tokens, mark=None):
        (mark or self.marker).write_text(str(int(tokens)), encoding="ascii")

    def over(self):
        """This worker and those it started have used more than its reservation. Not judged while others run: they return what they do not use."""
        return bool(self.path) and (_held(self.marker) or 0) < 0 and _marks(self.path) == [self.marker]

    def child_holds(self, *others):
        """Environment for the worker this one starts. others: reporters of the same worker for something else (its dollars)."""
        return {HOLDS: " ".join([*os.environ.get(HOLDS, "").split(), *(r.marker.name for r in (self, *others))])} if self.path else {}

    def done(self):
        """Everything is counted: what was not used is free again."""
        if not self.path:
            return
        if _held(self.marker) is None:  # nothing was reserved
            if not self.lost:
                self.marker.unlink(missing_ok=True)
            return
        with _file_lock(self.path):
            rest = _held(self.marker) - self.lost_hold
            if self.lost:
                self._keep(self.lost_hold)
            else:
                self.marker.unlink(missing_ok=True)
            if self.parent and _held(self.parent) is not None:
                self._keep(_held(self.parent) + rest, self.parent)

    def lose(self):
        """Some usage will never be known: the mark stays for good, and so does what was reserved for it."""
        self.lost, self.lost_hold = True, max(0, _held(self.marker) or 0) if self.path else 0
        self.begin()

    def reject(self):
        """The worker's only number is impossible: say so, unless somebody has reported a possible one. The mark stays."""
        if self.path:
            with _file_lock(self.path):
                if not self.path.exists():
                    self.path.write_text('{"tokens": null}', encoding="utf-8")

    def already(self):
        """Tokens other workers of the same run have reported so far."""
        n = tokens_in(self.path)[0] if self.path and self.path.exists() else 0
        return max(0, (n or 0) - self.last.get("tokens", 0))

    def report(self, payload):
        if not self.path or payload == self.last:
            return
        with _file_lock(self.path):
            out = dict(payload)
            if self.path.exists():
                if tokens_in(self.path)[1]:
                    return  # somebody wrote an impossible report: it stays, and TaskRail rejects it
                cur = load(self.path)
                out = {**cur, **payload}
                for k, v in payload.items():
                    if _number(v):
                        out[k] = v + (cur[k] if _number(cur.get(k)) else 0) - self.last.get(k, 0)
                        out[k] = round(out[k], 6) if isinstance(out[k], float) else out[k]
                    elif cur.get(k, v) != v:
                        out[k] = "mixed"
                out.pop("unsplit", None)
                rest = out["tokens"] - out["input"] - (out.get("output") or 0) if _number(out.get("input")) else 0
                if rest > 0:
                    out["unsplit"] = rest  # from a worker that gave only a total
            tmp = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex[:12]}.tmp")
            tmp.write_text(json.dumps(out), encoding="utf-8")
            for _ in range(40):
                try:
                    os.replace(tmp, self.path)  # a worker killed here leaves the old report or the new one, never half of one
                    break
                except OSError:  # Windows: somebody has the file open
                    time.sleep(0.05)
            else:
                tmp.unlink(missing_ok=True)
                self.lose()  # the last good report stays, as a lower bound
                return
            more, self.last = payload["tokens"] - self.last.get("tokens", 0), dict(payload)
            try:  # what is now counted is no longer reserved. If this fails, or the worker dies before it, both count: too much, never too little
                if _held(self.marker) is not None:
                    self._keep(max(self.lost_hold, _held(self.marker) - more) if self.lost else _held(self.marker) - more)
            except OSError:
                pass

    def clear(self):
        """The worker this mark was made for was never started."""
        if self.path:
            self.done()
            self.none_used()

    def none_used(self):
        """Nothing was started and nothing is outstanding: a measured zero."""
        if self.path and not self.path.exists() and not outstanding(self.path):
            self.report({"tokens": 0})


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _before(ex):
    """What the counters of an older TaskRail measured. After a rejected report its `tokens_used` was the limit, not a measurement."""
    return 0 if ex.get("usage_invalid_runs") else int(ex.get("tokens_used", 0) or 0)


def corrected(rows):
    """Spend-ledger rows in which a request settled as unknown has the tokens of its later `correction` row (routing.settle_row)."""
    late = {r.get("id"): r for r in rows if r.get("kind") == "correction"}
    keys = ("in", "cached", "out", "cache_write", "exit", "family", "native_session")
    return [{**r, **{k: late[r["id"]][k] for k in keys if k in late[r["id"]]}, "usage": late[r["id"]].get("usage", "observed"), "corrected": True}
            if r.get("kind") == "settle" and r.get("usage") == "unknown" and r.get("id") in late else r for r in rows]


# ---------------------------------------------------------------- the totals of a task (task["execution"])
def book(ex, run_id, usage, max_tokens=None):
    """Add one run to the task's counters, once per run id. `tokens_used` drives the budget; `tokens_measured` holds only reported numbers."""
    if ex.get("usage_booked_run") == run_id:
        return
    if "measured_runs" not in ex:
        ex["tokens_measured"] = _before(ex)  # recorded before these counters existed
        ex["usage_history_unknown"] = bool(ex.get("last_run"))
    ex["usage_booked_run"] = run_id
    ex.setdefault("measured_runs", 0)
    key = {"measured": "measured_runs", "partial": "partial_runs", "unreported": "unreported_runs", "malformed": "usage_invalid_runs"}[usage["status"]]
    ex[key] = int(ex.get(key, 0) or 0) + 1
    if usage["tokens"] is not None:
        ex["tokens_used"] = int(ex.get("tokens_used", 0) or 0) + usage["tokens"]
        ex["tokens_measured"] += usage["tokens"]
    elif usage["status"] == "malformed" and max_tokens is not None:
        ex["tokens_used"] = max(int(ex.get("tokens_used", 0) or 0), int(max_tokens))


def interrupted(ex, run_id, usage):
    """Book a run whose runner is gone. Its worker may live on and report more: `late` adds that."""
    if ex.get("usage_booked_run") != run_id:
        book(ex, run_id, usage, (ex.get("budget") or {}).get("max_tokens"))
        ex.setdefault("interrupted_usage", {})[run_id] = {"status": usage["status"], "tokens": usage["tokens"]}


def late(ex, folder, name="usage.json"):
    """Add what the workers of interrupted runs have reported since they were booked, as a difference. `folder` holds the runs' folders.
    A 0 changes nothing: from a run that was cut off it does not prove that nothing was used. A rejected report keeps its effect on the budget."""
    limit = (ex.get("budget") or {}).get("max_tokens")
    names = {"unreported": "unreported_runs", "partial": "partial_runs", "malformed": "usage_invalid_runs"}
    for run_id, was in (ex.get("interrupted_usage") or {}).items():
        now = read(pathlib.Path(folder) / run_id / name, stopped=True)
        more = max(0, (now["tokens"] or 0) - (was["tokens"] or 0))
        if was["status"] != "malformed" and now["status"] in ("partial", "malformed") and now["status"] != was["status"]:
            ex[names[was["status"]]] -= 1
            ex[names[now["status"]]] = int(ex.get(names[now["status"]], 0) or 0) + 1
            was["status"] = now["status"]
            if now["status"] == "malformed" and limit is not None:
                ex["tokens_used"] = max(int(ex.get("tokens_used", 0) or 0), int(limit))
        if more:
            covered = min(more, was.get("charged", 0))  # money.book charged the unknown part already: it is not counted twice
            if covered:
                was["charged"] -= covered
            if was["status"] != "malformed" or limit is None:
                ex["tokens_used"] = int(ex.get("tokens_used", 0) or 0) + more - covered
            ex["tokens_measured"] += more
            was["tokens"] = now["tokens"]
        path = pathlib.Path(folder) / run_id / name
        if was.get("charged") and path.exists() and not outstanding(path) and tokens_in(path)[1] is None:  # everything it stood for is reported now
            ex["tokens_used"] = max(0, int(ex.get("tokens_used", 0) or 0) - was.pop("charged"))


def summary(ex):
    """The task's usage for people and programs. `tokens` is None when no run reported a number; `complete` is False when it is a lower bound."""
    n = {k: int(ex.get(f, 0) or 0) for k, f in (("measured", "measured_runs"), ("partial", "partial_runs"), ("unreported", "unreported_runs"), ("malformed", "usage_invalid_runs"))}
    old = bool(ex.get("usage_history_unknown") if "measured_runs" in ex else ex.get("last_run"))
    total = int(ex["tokens_measured"] if "tokens_measured" in ex else _before(ex))
    known = n["measured"] + n["partial"] > 0 or total > 0
    missing = n["partial"] + n["unreported"] + n["malformed"] > 0 or old
    if not known and not missing:
        text = "none, no worker run yet"
    elif not known:
        text = "not reported"
    else:
        text = f"at least {total}" if missing else str(total)
    why = [f"{n['unreported']} run(s) reported no usage, so their cost is unknown"] if n["unreported"] else []
    why += [f"{n['partial']} run(s) ended before all usage was known"] if n["partial"] else []
    why += [f"{n['malformed']} run(s) gave an impossible number, which was rejected"] if n["malformed"] else []
    why += ["earlier runs may have gone uncounted (older TaskRail)"] if old and not why else []
    return {"tokens": total if known else None, "complete": not missing, "runs": n, "text": text, "why": "; ".join(why)}


def line(ex, max_tokens=None):
    s = summary(ex)
    held = "; the rest of the budget is treated as used" if s["runs"]["malformed"] and max_tokens is not None else ""
    limit = f"{max_tokens}" if max_tokens is not None else "no limit"
    kind = " (measured)" if s["complete"] and s["tokens"] is not None else ""
    return s["text"] + (f" ({limit})" if s["tokens"] is None and max_tokens is None else f" (limit {limit})" if s["tokens"] is None else f" of {limit}") + kind + ("; " + s["why"] if s["why"] else "") + held
