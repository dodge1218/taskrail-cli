"""Plain words for a person: how a worker ended, and where a task stands and what to do next. Display only, no gate decides by it."""
from __future__ import annotations

import os, re
from datetime import datetime

from . import boundary, money, redact, verify

_ERROR = re.compile(r"^(?!\s)[\w.]*(Error|Exception|Exit|Interrupt)\b|\b(error|fatal|panic|panicked|exception)\b\s*[:!\[]|command not found|not recognized as", re.I)


def _opaque(m):
    """Hide a long run of characters that looks random (a key of an unknown kind), keep words and names."""
    s = m.group(0)
    digits, upper, lower = sum(c.isdigit() for c in s), any(c.isupper() for c in s), any(c.islower() for c in s)
    return "<hidden>" if digits >= 3 or (digits and upper and lower) or (len(s) >= 32 and "_" not in s and "-" not in s) else s


def error_line(stdout, stderr, limit=300):
    """The last line that names an error, else the last line printed. Removed from it: values of secret-named variables, known key shapes, and
    every long random-looking string, because a worker may hold a key TaskRail never saw. A short or word-like password cannot be recognised."""
    for text in (stderr, stdout):
        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
        if lines:
            line = next((ln for ln in reversed(lines) if _ERROR.search(ln)), lines[-1])
            for name, value in os.environ.items():
                if len(value) >= 8 and boundary.SECRET_NAME.search(name):
                    line = line.replace(value, "<secret>")
            line = re.sub(r"[A-Za-z0-9+_=-]{16,}", _opaque, redact.redact_text(line, identity=False))
            return line if len(line) <= limit else line[:limit] + "..."
    return ""


def ending(state, return_code, killed, seconds, error, stderr_path, task_arg="", blocker=None, ended=""):
    """One line on how the worker ended. It never says that the work is right: only a proof does."""
    if killed:
        return f"Worker STOPPED: time limit of {seconds:g} s reached. The task's --max-minutes sets it."
    if ended == "budget":
        return "Worker STOPPED: the task's budget ended the run."
    if ended == "over":
        return f"Worker finished its turn, but went over the budget. Not checked yet. Next: taskrail proof{task_arg} --check-acceptance"
    if ended == "no_price":
        return f"Worker STOPPED: {blocker}"
    if return_code:
        return f"Worker CRASHED (exit {return_code}): {error or 'it printed no error'}. Full error: {stderr_path}"
    if state == "blocked":
        return f"Worker finished (exit 0), but its work was not taken over: {blocker}. Next: run the task again"
    silent = " It has printed nothing several times in a row; look at what it does." if state == "looping" else ""
    return f"Worker finished (exit 0). Not checked yet.{silent} Next: taskrail proof{task_arg} --check-acceptance"


def _later(a, b):
    try:
        return datetime.fromisoformat(str(a).replace("Z", "+00:00")) > datetime.fromisoformat(str(b).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return False


def optional_failures(rows):
    """Optional checks that did not pass. A pending manual one is not a failure."""
    return [r for r in rows if r.get("mandatory", True) is False and r.get("status") not in ("pass", "pending", "not_run")]


def optional_note(rows):
    bad = optional_failures(rows)
    if not bad:
        return ""
    names = "; ".join(f"{r.get('name')}" + (f" - {' '.join(str(r['reason']).split())[:200]}" if r.get("reason") else "") for r in bad[:3])
    return f"{len(bad)} optional check{'s' if len(bad) > 1 else ''} failed: {names} (does not block approval)"


def policy_shortfall(rows, policy):
    """What the project's proof policy asks for beyond the required checks, and is missing. These two settings count optional checks too."""
    passed, need = sum(r.get("status") == "pass" for r in rows), int(policy.get("required_acceptance_passes", 0))
    pending = sum(r.get("type") == "manual" and r.get("status") == "pending" for r in rows)
    out = [f"required_acceptance_passes={need}, observed={passed}"] if passed < need else []
    if pending and not policy.get("allow_pending_manual_checks", True):
        out.append(f"{pending} pending manual check(s) are not allowed")
    return out


def of(state, root, task, policy, active=True, seen=None):
    """(verdict, next step) of a stored task, from the live files: a verdict on older work is not shown as current.
    seen: a dict one listing shares, so that it reads the workspace once. Before anything is called verified the files are read again."""
    ex = task.get("execution") or {}
    st, last, cp = ex.get("state"), ex.get("last_run") or {}, ex.get("last_checkpoint") or {}
    approval = (task.get("approval") or {}).get("status")
    arg = "" if active else f" --task {task.get('id')}"
    proof, rerun = f"taskrail proof{arg} --check-acceptance", f"run it again, then taskrail proof{arg} --check-acceptance"
    used, limit = int(ex.get("tokens_used", 0) or 0), (ex.get("budget") or {}).get("max_tokens")
    over = ", over budget" if (limit is not None and used > int(limit)) or money.overrun(ex) else ""
    more = f"taskrail budget{arg} {'--max-usd' if str(last.get('limit', '')).startswith('dollar') or money.left(ex) == 0 else '--max-tokens'} N"
    if st == "running":
        return "running" + over, "wait until the worker has ended"
    if approval == "rejected":
        return "rejected" + over, "a person rejected this work; correct it and " + rerun
    if approval == "revision_requested" and st == "revision_requested":
        return "revision requested" + over, "make the requested change: " + rerun
    raised = cp.get("limits_changed") and money.left(ex) != 0 and (limit is None or used < int(limit))  # by a person, since this happened
    refused = st == "blocked" and str(cp.get("latest_action", "")).startswith("run refused")
    checked = (task.get("verification") or {}).get("checked_at")
    current = checked and (st in ("proof_ready", "approved") or refused or (st != "interrupted" and _later(checked, last.get("finished_at") or cp.get("timestamp"))))
    if refused and raised and not current:
        return "not verified" + over, f"a person changed the limit since; {rerun}"
    if refused and not current:
        return "refused" + over, f"no worker was started: {cp.get('observed_blocker')}. See what is there with {proof}, or allow more in total: {more}"
    if not current:
        if st == "interrupted":
            return "stopped" + over, "the run was interrupted; " + rerun
        if st == "killed":
            return "stopped" + over, f"the time limit was reached; allow more with --max-minutes in a new task, or {rerun}"
        if last.get("ended") == "no_price" and st == "blocked":
            return "stopped, no price" + over, f"{cp.get('observed_blocker')}; then {rerun}"
        if last.get("ended") == "budget" and st == "blocked" and raised:
            return "stopped at the budget" + over, f"a person changed the limit since; {rerun}"
        if last.get("ended") == "budget" and st == "blocked":
            return "stopped at the budget" + over, f"see what is there with {proof}, or allow more in total: {more}, then run it again"
        if last.get("ended") == "over" and st == "blocked":
            return "not verified" + over, f"the worker finished its turn, but went over the budget; {proof}"
        if last and last.get("return_code") and st == "blocked":
            return "crashed" + over, f"correct this and {rerun}: {last.get('error') or 'exit ' + str(last['return_code'])}"
        if st == "blocked":
            return "not verified" + over, f"{cp.get('observed_blocker') or 'the run was blocked'}; {rerun}"
        if st in ("checkpointed", "idle", "looping"):
            return "not verified" + over, proof
        return "not started" + over, f"taskrail run{arg} --adapter shell --command \"your worker\""
    now = verify.current_state(state, root, task, policy, seen)
    if now["status"] == "verified" and seen is not None:
        now = verify.current_state(state, root, task, policy)
    why = " ".join("; ".join(now["reasons"][:2]).split())[:400]
    if not now["fresh"]:
        return "not verified" + over, f"{proof} ({why})"
    if now["status"] == "failed":
        rows = [r for r in (now.get("record") or {}).get("checks", []) if r.get("mandatory", True)]
        passed = sum(r.get("status") == "pass" for r in rows)
        word = f"partly done, {passed} of {len(rows)} checks passed" if passed else "failed"
        return word + over, f"give the worker this reason, {rerun}: {why}"
    if now["status"] == "stopped":
        return "stopped" + over, f"a person must settle this, the goal is not met: {why}"
    if now["status"] != "verified":
        if "no mandatory acceptance check" in why:
            return "not verified" + over, "nothing can be checked: make a task with --check-command"
        if "the user said no to this check" in why:
            return "not verified" + over, "a person must decide: a required check did not run because the user refused it; the other results are in taskrail review"
        if "(not_run)" in why:
            return "not verified" + over, proof
        return "not verified" + over, f"a person or reviewer must decide: {why}"
    note = optional_note((now.get("record") or {}).get("checks", []))
    word = "verified" + (f", {len(optional_failures(now['record']['checks']))} optional failed" if note else "") + over
    if approval == "approved" and not verify.approval_problems(state, root, task, task.get("approval"), policy):
        return word, "approved; nothing left to do here (before publishing: taskrail gate publish)"
    if last and last.get("return_code") != 0:
        return word, f"the checks pass, but the last worker did not end normally, so approve refuses; {rerun}"
    short = policy_shortfall((now.get("record") or {}).get("checks", []), policy)
    if short:
        return word, f"the required checks pass, but the project's proof policy does not allow approval: {'; '.join(short)}"
    if st not in ("proof_ready", "approved") and not refused:
        return word, f"{proof} (approve needs its proof packet)"
    return word, f"look at it with taskrail review, then taskrail approve{arg} --by NAME"
