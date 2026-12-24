"""TaskRail lanes controller as an MCP server (stdio, JSON-RPC 2.0, standard library only).

OpenClaw connects it with:  openclaw mcp add taskrail --command python3 --arg <path>/mcp_server.py
Tools: taskrail_plan, taskrail_start, taskrail_status, taskrail_result, taskrail_stop.

Resource model (also stated in the server instructions the agent receives):
  * The run budget is a ledger. taskrail_start reserves an allowance for the orchestrating agent itself; every worker
    session must be ADMITTED (atomic reservation of cap + headroom) before it starts. Admission is a hard limit.
  * Provider-side consumption inside a running session is observed per inference call and the session is stopped at its
    cap; a call already sent cannot be recalled, so per-session caps are soft (covered by the reserved headroom).
  * taskrail_status shows live spend, reservations, running sessions with timers, and what remains, so the agent can
    decide during execution (wait, stop, or report), not only read a bill afterwards.
"""
import calendar, glob, json, os, re, shlex, shutil, signal, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dispatch  # noqa: E402
import run  # noqa: E402
from taskrail import ledgerdb, proctree  # noqa: E402

ORCH_AGENT = os.environ.get("TR_ORCH_AGENT", "trorch")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")   # it becomes a file name and part of a command line
STOP_WAIT = float(os.environ.get("TR_STOP_WAIT", "30"))   # stays under the 90 s per-tool-call watchdog
ORCH_ALLOWANCE = int(os.environ.get("TR_ORCH_ALLOWANCE", "150000"))

INSTRUCTIONS = (
    "TaskRail runs multi-part engineering and security work for you: it decomposes the work into lane tasks, admits "
    "each worker session against a hard token reservation, runs workers in OpenShell sandboxes with timers, verifies "
    "every deliverable itself, retries only what failed, and returns a reconciled resource receipt. Use it instead of "
    "doing lane work yourself. Flow: taskrail_plan (no cost) -> taskrail_start -> taskrail_status with wait_seconds "
    "(each call waits at most 60 s; keep calling until done is true; check spend and remaining budget while it runs and "
    "call taskrail_stop if the budget is at risk) -> taskrail_result. The run continues even if your turn ends; "
    "taskrail_result can be called later. "
    "Budgets are in tokens. Admission is hard; provider-side use inside a running session is soft (stopped at its cap).")


def lanes_available():
    return sorted(os.listdir(os.path.join(run.FIXTURE, "lanes")))


def ledger(run_id, limit):
    return dispatch.Budget(os.path.join(run.RUNS, f"{run_id}.ledger.db"), run_id, limit, run.HEADROOM)


def valid_run_id(run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id) or ".." in run_id:
        raise ValueError("run_id may contain only letters, digits, '.', '_' and '-' (at most 64)")
    return run_id


def receipts(run_id):
    p = os.path.join(run.RUNS, f"{run_id}.progress.jsonl")
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []


def meta(run_id):
    return json.load(open(os.path.join(run.RUNS, f"{run_id}.meta.json")))


def run_end(run_id, t0):
    """When a run was over; infinity while it runs or is about to start."""
    try:
        with open(os.path.join(run.RUNS, f"{run_id}.json")) as f:
            return json.load(f)["t1"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if controller_alive(run_id) or starting(run_id):
        return float("inf")
    return max([t0] + [r["ts"] for r in receipts(run_id) if not r.get("reconciled")])


def orch_window(run_id, since):
    """Until when the orchestrator's calls belong to this run: the start of the next run. None if another run was under way at the same
    time: its calls carry no run, so they cannot be told apart."""
    until, end = float("inf"), run_end(run_id, since)
    for p in glob.glob(os.path.join(glob.escape(run.RUNS), "*.meta.json")):
        other = os.path.basename(p)[:-len(".meta.json")]
        try:
            m = meta(other)
            t0 = m["t0"]
            if other == run_id or m.get("orch_agent", ORCH_AGENT) != ORCH_AGENT:
                continue
            if t0 >= since and end > t0 or t0 < since and run_end(other, t0) > since:
                return None
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if t0 >= since:
            until = min(until, t0)
    return until


def epoch(ts):
    """(earliest, latest) moment that a recorded time can mean: a time without a fraction covers its whole second."""
    whole, _, fraction = ts.rstrip("Z").partition(".")
    t = calendar.timegm(time.strptime(whole[:19], "%Y-%m-%dT%H:%M:%S"))
    return (t + float("0." + fraction),) * 2 if fraction.isdigit() else (t, t + 0.999)


def orch_usage(since, run_id=None):
    """Orchestrator calls made since the run started (its session may have begun earlier), up to the start of the next run. None: no readable
    record, e.g. another agent or runtime is asking, or a call that may belong to another run. That is unknown use, not 0.
    AtLeast: a turn is still open (the one that asks for the result always is) or was cut off."""
    until = orch_window(run_id, since) if run_id else float("inf")
    if until is None:
        return None
    got, final = [], True
    for f in run.rollouts(since):
        if f"/agents/{ORCH_AGENT}/" not in f:
            continue
        for c in run.parse_rollout(f)[1]:
            first, last = epoch(c["at"] or "1970-01-01T00:00:00")
            if any(first < edge <= last for edge in (since, until)):
                return None
            if since <= first < until:
                got.append(c["total"])
        final = final and not any(t["end"] != "complete" and epoch(t["at"])[0] < until and (not t["end"] or epoch(t["end_at"])[1] >= since) for t in run.turns(f))
    if not got or not all(run.countable(n) for n in got):
        return None
    return sum(got) if final else ledgerdb.AtLeast(sum(got))


def worker_sessions(run_id, limit):
    """The run's worker sessions as the ledger has them. The progress file is only a log: a crash can leave a line out."""
    return [s for s in ledger(run_id, limit).sessions() if s["label"] != "orchestrator"]


def worker_use(sessions):
    """(tokens measured, ended sessions whose use is not known). An unreadable session is settled with an estimate (older versions: with 0); neither is a measurement."""
    ended = [s for s in sessions if s["booked"] is not None]
    known = [s["booked"] for s in ended if not s["estimated"] and (s["booked"] or s["owned"])]
    return int(sum(known)), len(ended) - len(known)


def controller_alive(run_id):
    try:
        pid, _, since = open(os.path.join(run.RUNS, f"{run_id}.pid")).read().strip().partition(" ")
        return not proctree.gone(int(pid), since or None)
    except (OSError, ValueError):
        return False


def starting(run_id):
    """No controller yet, but the process that starts it may still do so, however slow it is. (Runs of older versions name no starter: one minute.)"""
    if os.path.exists(os.path.join(run.RUNS, f"{run_id}.pid")):
        return False
    m = meta(run_id)
    return time.time() - m["t0"] < 60 or "starter" in m and not ledgerdb.owner_gone(m["starter"])


def reconcile(run_id):
    """Settle everything a run that is over left reserved. Does nothing while its controller runs or is about to start."""
    try:
        t0 = meta(run_id)["t0"]
        if controller_alive(run_id) or starting(run_id):
            return []
    except (OSError, ValueError, KeyError):
        return []
    return run.reconcile(run_id, orch=lambda: orch_usage(t0, run_id), ownerless=True)


def remove_sandboxes(run_id):
    """Delete the sandboxes that a run which is over left behind, and say what is still there."""
    if not os.path.exists(os.path.join(run.RUNS, f"{run_id}.progress.jsonl")):   # no controller yet: it must find the lock free when it comes
        return {"sandboxes_deleted": [], "sandboxes_left": {}}
    try:
        with run.workspaces.run_lock(run.BASE, run_id):   # held by the controller as long as it lives
            going_on = run.end_sessions(run_id)   # first: a turn that goes on would create its sandbox again
            deleted, left = run.remove_sandboxes(run_id, 20)
    except RuntimeError:
        return {"sandboxes_note": "the run is still going on: its sandboxes were not touched"}
    return {"sandboxes_deleted": deleted, "sandboxes_left": left,
            **({"sessions_not_ended": going_on, "sessions_note": "OpenClaw may still work on these sessions and create their sandboxes again; tell the user, and call taskrail_stop again later"} if going_on else {})}


def t_plan(a):
    lanes = a.get("lanes") or lanes_available()
    bad = [l for l in lanes if l not in lanes_available()]
    if bad:
        return {"error": f"unknown lanes {bad}; available: {lanes_available()}"}
    budget = int(a.get("budget_tokens", 600000))
    plan = dispatch.plan_delegation([run.lane_estimate(l) for l in lanes])
    per_session = run.WORKER_CAP + run.HEADROOM
    worker_budget = budget - ORCH_ALLOWANCE
    sessions = 2 * len(lanes) if plan["mode"] == "delegate" else 1   # work and independent review of each lane, when nothing has to be repeated
    covered, full = max(0, worker_budget // per_session), ORCH_ALLOWANCE + sessions * per_session
    used = run.used_percent()
    quota = used is not None and used >= run.STOP_USED
    route = run.usage_problem()
    return {"lanes": lanes, "policy": plan["mode"],
            "policy_reason": "one agent: delegation overhead exceeds the context it saves" if plan["mode"] == "single"
            else "separate bounded sessions: lanes are independent and carried context would exceed per-session overhead",
            "tasks": [f"{l}:{p}" for l in lanes for p in ("research+fix", "verify", "retry if needed", "independent review", "verify", "repair if needed")]
            if plan["mode"] == "delegate" else ["all lanes in one session", "verify", "automatic feedback if needed"],
            "budget_tokens": budget, "orchestrator_allowance": ORCH_ALLOWANCE, "worker_budget": worker_budget,
            "per_session_reservation": per_session, "per_session_cap_soft": run.WORKER_CAP, "per_session_timer_s": run.TURN_TIMEOUT,
            "max_concurrent": min(run.CONCURRENCY, len(run.workspaces.worker_agents(run.BASE, run.STATE, run.AGENT["T"]))) if plan["mode"] == "delegate" else 1,
            "sessions_admittable_at_once": covered, "sessions_needed_at_least": sessions, "budget_that_covers_them_fully_used": full,
            "budget_note": (f"The budget is {budget} tokens; if the user named another number, plan again with theirs. It covers {covered} worker session(s) that use all "
                            f"they reserve; the work needs at least {sessions}. " + ("" if covered >= sessions else
                            "Unused tokens become free when a session ends, so it can still be enough; if not, later sessions (often the reviews) are refused. ")
                            + f"{full} tokens cover {sessions} full sessions; a retry or repair needs more."),
            "weekly_quota": {"used_percent": used, "stops_at_percent": run.STOP_USED,
                             "note": "Separate from the token budget: no session starts once this much of the subscription's week is used. "
                                     + ("The current use is not known." if used is None else "As last reported by the provider.")},
            "warning": route or (f"weekly quota guard: {used:g}% of the subscription's week is used and no session starts from {run.STOP_USED:g}% on; tell the user. "
                        "A larger token budget does not change this" if quota else
                        None if worker_budget >= per_session else "budget too small to admit even one worker session")}


def t_start(a):
    rid = valid_run_id(a.get("run_id") or time.strftime("TR-%Y%m%d-%H%M%S"))
    p = t_plan(a)
    if "error" in p:
        return p
    if p["warning"]:
        return {"error": p["warning"], "plan": p}
    if not shutil.which("setsid"):
        return {"error": "taskrail_start needs the setsid command (Linux): the controller must outlive this server. Nothing was started or reserved."}
    if os.path.exists(os.path.join(run.RUNS, f"{rid}.meta.json")):
        return {"error": f"run {rid} already exists; use another run_id"}
    os.makedirs(run.RUNS, exist_ok=True)
    try:
        open(os.path.join(run.RUNS, f"{rid}.started"), "x").close()   # two starts at the same moment: one gets the id
    except FileExistsError:
        return {"error": f"run {rid} already exists; use another run_id"}
    t0 = time.time()

    def write_meta(orch_rid):
        path = os.path.join(run.RUNS, f"{rid}.meta.json")
        with open(path + ".tmp", "w") as f:
            json.dump({"run_id": rid, "t0": t0, "budget": p["budget_tokens"], "lanes": p["lanes"], "orch_rid": orch_rid, "orch_agent": ORCH_AGENT, "starter": ledgerdb.owner()}, f)
        os.replace(path + ".tmp", path)
    write_meta(None)   # before the reservation: if this server dies in between, reconcile finds the run and settles it
    b = ledger(rid, p["budget_tokens"])
    orch_rid = b.admit("orchestrator", ORCH_ALLOWANCE - run.HEADROOM, owned=False)   # reserve the orchestrator's own allowance
    write_meta(orch_rid)
    env = dict(run.boundary.child_env("worker"), LN_LIMIT=str(p["budget_tokens"]), LN_PROTOCOL="lean" if os.environ.get("LN_PROTOCOL") == "lean" else "amend1", LN_BUDGET_NOTE="1")
    # fully detached (own session, reparented): the controller must survive the MCP connection being closed
    pidf = os.path.join(run.RUNS, f"{rid}.pid")
    cmd = " ".join(["echo $$ >", shlex.quote(pidf), "; exec", shlex.join([sys.executable, "-u", os.path.join(HERE, "run.py"), "run", "T", rid, *p["lanes"]]),
                    ">", shlex.quote(os.path.join(run.RUNS, f"{rid}.controller.log")), "2>&1"])
    subprocess.run(["setsid", "-f", "sh", "-c", cmd], env=env, cwd=HERE, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"run_id": rid, "started": True, "plan": p,
            "next": "call taskrail_status with wait_seconds to follow spend and progress"}


def t_status(a):
    rid = valid_run_id(a["run_id"])
    m = meta(rid)
    wait = max(0, min(int(a.get("wait_seconds", 0)), 60))   # stays under OpenClaw's 90 s per-tool-call watchdog
    seen = len(receipts(rid))
    end = time.time() + wait
    while time.time() < end and len(receipts(rid)) == seen and not os.path.exists(os.path.join(run.RUNS, f"{rid}.json")):
        time.sleep(3)
    rs = receipts(rid)
    b = ledger(rid, m["budget"])
    sessions, running = worker_sessions(rid, m["budget"]), {}
    held = {s["label"] for s in sessions if s["booked"] is None}
    for r in rs:
        k = f"{r['lane']}:{r['phase']}"
        if r["event"] == "admitted":
            running[k] = r
        elif r["event"] == "settled":
            running.pop(k, None)
    now = time.time()
    live = [{"session": k, "elapsed_s": round(now - r["ts"]), "timer_s": r["timer_s"], "reserved": r["reserved"],
             "used_so_far": run.tagged_usage(f"RUNTAG {rid}/{k.replace(':', '/')}", r["ts"])} for k, r in running.items() if k in held]
    settled, unknown = worker_use(sessions)
    done = os.path.exists(os.path.join(run.RUNS, f"{rid}.json"))
    return {"run_id": rid, "done": done, "controller_alive": done or controller_alive(rid), "elapsed_s": round(now - m["t0"]), "budget_tokens": m["budget"],
            "worker_tokens_settled": settled, "worker_sessions_usage_unknown": unknown, "orchestrator_tokens_so_far": orch_usage(m["t0"], rid),
            "committed_spent_plus_reserved": int(b.committed()), "unreserved": int(m["budget"] - b.committed()),
            "running_sessions": live,
            "lanes": {l: [f"{r['phase']}:{r['event']}" + (f"={'PASS' if r['ok'] else 'FAIL'}" if r["event"] == "accept" else "")
                          for r in rs if r["lane"] in (l, "all")] for l in m["lanes"]},   # "all": one session for every lane
            "refused": [r for r in rs if r["event"] == "refused"]}


def t_result(a):
    rid = valid_run_id(a["run_id"])
    m = meta(rid)
    p = os.path.join(run.RUNS, f"{rid}.json")
    if not os.path.exists(p):
        no = [r["reason"] for r in receipts(rid) if r["event"] == "refused" and r["phase"] == "start"]
        if no:
            reconcile(rid)
            return {"done": False, "refused": True, "verified": False, "reason": no[-1], "hint": "the run was refused before any model call; nothing was done"}
        if not controller_alive(rid):
            reconcile(rid)
            s, (settled, unknown) = ledger(rid, m["budget"]).summary(), worker_use(worker_sessions(rid, m["budget"]))
            return {"done": False, "stopped": True, "verified": False, **remove_sandboxes(rid),
                    "hint": "the run was stopped or crashed before its final verification; nothing it produced counts as verified",
                    "worker_tokens_settled": settled, "worker_sessions_usage_unknown": unknown,
                    "orchestrator_tokens_so_far": orch_usage(m["t0"], rid),
                    "charged_measured": s["measured"], "charged_as_estimate": s["estimated"], "still_reserved": s["reserved"],
                    "reserved_note": "charged_as_estimate: the use could not be read, so the whole reservation is charged. "
                                     "still_reserved: a process of the run may still be running; ask again later"}
        return {"done": False, "hint": "still running; call taskrail_status with wait_seconds"}
    rec = json.load(open(p))
    b = ledger(rid, m["budget"])
    reconcile(rid)                         # the orchestrator's allowance, and sessions whose use was not known when they ended
    orch = orch_usage(m["t0"], rid)
    rs = receipts(rid)
    sessions = worker_sessions(rid, m["budget"])
    worker_settled, unknown = worker_use(sessions)
    calls = [c["total"] for c in rec["calls"] if c["agent"] != ORCH_AGENT]
    provider_workers = sum(n or 0 for n in calls)
    final = (rec["checks"][-1]["acceptance"] if rec["checks"] else [])
    ws = run.result_dir(rid)   # this run's own result; a worker's workspace may already hold another run
    lanes = {}
    for acc in final:
        try:
            fs = json.load(open(f"{ws}/lanes/{acc['lane']}/findings.json"))["findings"]
        except Exception:  # noqa: BLE001
            fs = []
        why = (rec.get("unreviewed") or {}).get(acc["lane"])   # findings, PoCs or code that no reviewer has seen in this form
        lanes[acc["lane"]] = {"reported_findings_verified": acc["ok"] and not why if fs else None, "findings": [f"{f.get('id')} {f.get('cwe')} {f.get('function')}" for f in fs],
                              "open_problems": acc["problems"][:5] + ([f"independent review: {why}"] if why else []),
                              "recovery": [r["phase"] for r in rs if r["lane"] == acc["lane"] and r["event"] == "admitted"
                                           and r["phase"] in ("retry", "retry2", "repair", "review2")] +
                              [r["phase"] for r in rs if r["lane"] == "all" and r["event"] == "admitted" and r["phase"] != "single0"]}
    for v in rec.get("violations") or []:
        for l in ([v["lane"]] if v["lane"] in lanes else lanes):
            lanes[l].setdefault("discarded_changes_outside_its_folder", []).append({"phase": v["phase"], "changed": v["changed"][:5]})
    single = any(r["lane"] == "all" for r in rs)
    return {"done": True, "run_id": rid, "wall_s": rec["wall_s"], "lanes": lanes,
            "what_verified_means": ("each REPORTED finding has a PoC that fails on the original code and passes on the fix, "
                                    "functional tests pass, and a review covers it (with separate sessions: the reviewer saw it in its final form). null: nothing was reported, so nothing was verified. "
                                    "It does NOT prove the lane has no other vulnerabilities; say so when you report."),
            "say_to_the_user": (f"{sum(len(x['findings']) for x in lanes.values() if x['reported_findings_verified'])} reported findings passed their own "
                                "checks. That counts what was reported, not what exists: issues that were missed, or fixed without being reported, are not "
                                "in this number, and the category given to a finding was not checked."),
            "review": ("written by the SAME session that did the work: not independent; say so" if single else
                       "written by a separate session of the same agent and model, not by a person"),
            "acceptance_check": "written by the benchmark's author and restored from a clean copy before each use; no worker can change it",
            "receipt": {"budget_tokens": m["budget"], "ledger_committed_final": int(b.committed()),
                        "worker_sessions": sum(s["booked"] is not None for s in sessions),
                        "worker_tokens_ledger": worker_settled, "worker_sessions_usage_unknown": unknown, "worker_tokens_provider_reported": provider_workers,
                        "ledger_vs_provider_difference": None if unknown or None in calls else worker_settled - provider_workers,
                        "orchestrator_tokens_since_start": orch,
                        "orchestrator_charge": "still reserved" if any(s["label"] == "orchestrator" and s["booked"] is None for s in b.sessions()) else
                        "estimate, corrected by a later taskrail_result" if any(s["label"] == "orchestrator" and s["estimated"] for s in b.sessions()) else "measured",
                        "orchestrator_note": "calls made before taskrail_start (planning) are not in the ledger reservation", "refused_admissions": sum(1 for r in rs if r["event"] == "refused"),
                        "sessions_stopped_at_cap": sum(1 for r in rs if r.get("stopped_at_cap")),
                        "sandboxes_left": rec.get("sandboxes_left") or {},
                        "limits": "admission hard (ledger reservation); per-session cap soft (provider-side, stop on observation)"}}


def t_stop(a):
    rid = valid_run_id(a["run_id"])
    was_alive = controller_alive(rid)
    if was_alive and not hasattr(os, "killpg"):   # taskrail_start refuses to start one here
        return {"stopped": False, "reason": "a run can only be stopped on the system that started it"}
    if was_alive:
        try:
            pgid = os.getpgid(int(open(os.path.join(run.RUNS, f"{rid}.pid")).read().split()[0]))
            for sig, wait in ((signal.SIGTERM, STOP_WAIT), (signal.SIGKILL, 5)):   # the controller settles its sessions, then ends
                os.killpg(pgid, sig)
                end = time.time() + wait
                while time.time() < end and controller_alive(rid):
                    time.sleep(0.2)
            # the second signal is always sent: a session may have left something in the group that ignored the first
        except ProcessLookupError:
            pass                                   # it ended by itself meanwhile
    done, end = reconcile(rid), time.time() + 5
    while was_alive and not controller_alive(rid) and time.time() < end and any(s["booked"] is None for s in worker_sessions(rid, meta(rid)["budget"])):
        time.sleep(0.2)                            # a killed worker needs a moment to be gone
        done += reconcile(rid)
    out = {"stopped": was_alive and not controller_alive(rid)}
    if not was_alive:
        out["reason"] = "controller not running"
    if os.path.exists(os.path.join(run.RUNS, f"{rid}.meta.json")):
        s = ledger(rid, meta(rid)["budget"]).summary()
        out.update(settled_now=len(done), charged_measured=s["measured"], charged_as_estimate=s["estimated"], still_reserved=s["reserved"],
                   note="unused reservations are released; sessions that were cut off are charged in full until their use is final: "
                        "a later taskrail_result corrects that where the runtime recorded that the turn was completed")
    out.update(remove_sandboxes(rid))
    if out.get("sandboxes_left"):
        out["sandboxes_note"] = "these sandboxes are still there, each with the reason; tell the user. Calling taskrail_stop again tries this run's own again"
    return out


TOOLS = {
    "taskrail_plan": (t_plan, "Preview decomposition, policy and budget for lane work (no cost, nothing starts).",
                      {"lanes": {"type": "array", "items": {"type": "string"}, "description": "lane names; default all"},
                       "budget_tokens": {"type": "integer", "description": "total token budget incl. your own allowance"}}, []),
    "taskrail_start": (t_start, "Start the work: reserve your allowance, then admit and run worker sessions in OpenShell.",
                       {"lanes": {"type": "array", "items": {"type": "string"}}, "budget_tokens": {"type": "integer"},
                        "run_id": {"type": "string"}}, ["budget_tokens"]),
    "taskrail_status": (t_status, "Live progress and resources: spend, reservations, running sessions with timers, remaining.",
                        {"run_id": {"type": "string"}, "wait_seconds": {"type": "integer", "description": "block up to this long (max 60) for new progress"}},
                        ["run_id"]),
    "taskrail_result": (t_result, "Final verified deliverables per lane and the reconciled resource receipt.",
                        {"run_id": {"type": "string"}}, ["run_id"]),
    "taskrail_stop": (t_stop, "Stop a run (e.g. to protect the budget) and settle its reservations. Its sandboxes are deleted. On a run that crashed: only settle and delete.",
                      {"run_id": {"type": "string"}}, ["run_id"]),
}


def reply(i, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": i}
    msg.update({"error": error} if error else {"result": result})
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def main():
    if sys.argv[1:2] == ["reconcile"] and len(sys.argv) == 3:   # python3 mcp_server.py reconcile RUN_ID
        rid = valid_run_id(sys.argv[2])
        print(json.dumps({"settled": reconcile(rid), **remove_sandboxes(rid)}))
        return
    for line in sys.stdin:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        meth, i = m.get("method"), m.get("id")
        if i is None:
            continue  # notification
        if meth == "initialize":
            reply(i, {"protocolVersion": (m.get("params") or {}).get("protocolVersion", "2025-06-18"),
                      "capabilities": {"tools": {}}, "serverInfo": {"name": "taskrail-lanes", "version": "0.1.0"},
                      "instructions": INSTRUCTIONS})
        elif meth == "ping":
            reply(i, {})
        elif meth == "tools/list":
            reply(i, {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": props, "required": req}}
                                for n, (_, d, props, req) in TOOLS.items()]})
        elif meth == "tools/call":
            p = m.get("params") or {}
            fn = TOOLS.get(p.get("name"), (None,))[0]
            if fn is None:
                reply(i, error={"code": -32602, "message": f"unknown tool {p.get('name')}"})
                continue
            try:
                out = fn(p.get("arguments") or {})
                reply(i, {"content": [{"type": "text", "text": json.dumps(out)}], "isError": "error" in out})
            except Exception as e:  # noqa: BLE001
                reply(i, {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True})
        else:
            reply(i, error={"code": -32601, "message": f"method not found: {meth}"})


if __name__ == "__main__":
    main()
