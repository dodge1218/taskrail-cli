"""A numbered permission request that an agent makes and a person answers: "everything except number 4".

TaskRail writes the list itself, from the task that will run, so what the person reads is what TaskRail then compares with. The agent adds only
the uses TaskRail cannot see (an outside service), in quotes. The answer comes from a terminal (`taskrail authorize --request ID`) or from the
client's own prompt (MCP elicitation, mcp_server.py). The agent can pass on a "no" it got in a chat, because that only takes away; it has no
way to pass on a "yes". Same limits as authorization.py: a program of the same OS user that leaves TaskRail aside can write the record itself.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import uuid
from pathlib import Path

from . import authorization as auth
from . import boundary, money

TASK_DAYS = 7  # "this task only" ends then, also when the task is never finished
ENFORCED = ("worker", "command", "check")
HOW_TO_ANSWER = 'Answer: all, none, 1,3 or: all except 4. Add "for 30 days" to allow it for later tasks too.'


def _line(text: str, limit: int) -> str:
    """An agent's words on one line, without characters that move the cursor or hide text: they cannot look like another item."""
    out = " ".join("".join(c if c.isprintable() else " " for c in str(text)).split()).replace('"', "'")
    return out if len(out) <= limit else out[:limit - 3] + "..."


def _file(rid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{16}", rid or ""):
        raise SystemExit("A request ID has 16 characters (0-9, a-f). The agent gives it to you with the list.")
    return auth._dir() / "requests" / f"{rid}.json"


def create(root, *, uses=(), command: str | None = None, days: int | None = None, estimate: str = "", task_id: str | None = None, write: bool = True):
    """Write down what the agent needs for this task. Grants nothing. The ID is made from the content, so a changed file no longer fits its ID.
    write=False: only the request as it would be, nothing is stored."""
    from . import cli, verify
    root = Path(root).resolve()
    task = cli.read_json(cli.task_file_path(root, task_id))
    budget = task["execution"]["budget"]
    try:
        rec = auth.stored(root)[0]
    except SystemExit:
        rec = {}
    if not (auth._num(budget.get("max_tokens")) and auth._num(budget.get("max_minutes"))):
        raise SystemExit("The task needs a token limit and a time limit before you can ask for permission.")
    if days is not None and not 1 <= days <= auth.DEFAULT_DAYS:
        raise SystemExit(f"days must be 1 to {auth.DEFAULT_DAYS}.")
    declared = task.get("deliverables") or (verify.latest_contract(cli.state_path(root), task["id"]) or {}).get("deliverables") or []
    worker = rec.get("worker") or rec.get("known_worker")
    own = task["execution"].get("agent_command")
    command = command or (own if own and own != "dry-run" and not worker else None)
    if not command and not worker:
        raise SystemExit("No worker is known for this project. Name the exact worker command with `command`, or let the user run: taskrail authorize --worker \"...\"")
    items = [["read", ""], ["change", ", ".join(map(str, declared))], ["command", command] if command else ["worker", worker]]
    items += [["check", c] for c in dict.fromkeys(c.get("command") for c in task.get("acceptance_checks", [])) if c]
    items += [["other", _line(u, 200)] for u in uses if _line(u, 200)]
    for kind, value in items:
        if kind in ENFORCED and not all(c.isprintable() for c in (" ".join(value) if kind == "worker" else value)):
            raise SystemExit(f"The {kind} contains a line break or a character that cannot be shown, so nobody could judge it. Use a plain command line.")
    if len(items) > 30:
        raise SystemExit("Too many items for one request (at most 30).")
    req = {"nonce": uuid.uuid4().hex, "created": time.time(), "project": auth._project(root), "task": task["id"], "goal": _line(task.get("goal", ""), 300), "days": days,
                      "max_tokens": budget["max_tokens"], "max_minutes": budget["max_minutes"], "max_usd": budget.get("max_usd"), "estimate": _line(estimate, 200), "items": items}
    if not write:
        return {**req, "id": ""}
    raw = json.dumps(req, ensure_ascii=False).encode("utf-8")
    rid = hashlib.sha256(raw).hexdigest()[:16]
    f = _file(rid)
    f.parent.mkdir(parents=True, exist_ok=True)
    for old in f.parent.glob("*.json"):
        try:
            if time.time() - old.stat().st_mtime > 30 * 86400:
                old.unlink()
        except OSError:
            pass
    f.write_bytes(raw)
    return rid


def missing(root, task_id: str, command: str | None = None) -> bool:
    """Is the worker or a check of this task not allowed yet? A refused check is not missing: the person has answered."""
    req = create(root, command=command, task_id=task_id, write=False)
    return any(s == "open" or (s == "refused" and k != "check") for s, (k, _) in zip(states(root, req), req["items"]) if k in ENFORCED)


def answered(root, req: dict) -> bool:
    try:
        return req["id"] in auth.stored(root)[0].get("answers", {})
    except SystemExit:
        return False


def read(root, rid: str) -> dict:
    try:
        raw = _file(rid).read_bytes()
    except OSError:
        raise SystemExit(f"There is no request {rid}.") from None
    if hashlib.sha256(raw).hexdigest()[:16] != rid:
        raise SystemExit(f"Request {rid} was changed after it was made. Nothing was allowed. Let the agent ask again.")
    req = json.loads(raw.decode("utf-8"))
    if req["project"] != auth._project(root):
        raise SystemExit(f"Request {rid} belongs to another project folder: {req['project']}. Run the command there.")
    if time.time() - req["created"] > TASK_DAYS * 86400:
        raise SystemExit(f"Request {rid} is older than {TASK_DAYS} days. Let the agent ask again.")
    return {**req, "id": rid}


def _entry(kind: str, value) -> str:
    return auth.WORKER if kind == "worker" else value


def _text(kind: str, value, req: dict) -> str:
    limits = f"stopped after {req['max_minutes']:g} minutes"
    if kind == "read":
        return "read the files of this project"
    if kind == "change":
        return f"change these files: {_line(value, 600)}" if value else "change files in this project (the task names none)"
    if kind == "worker":
        return f"start a second AI agent, your worker: {auth.shlex.join(value)} ({limits})"
    if kind == "command":
        return f"start this program as the worker: {value} ({limits})"
    return f"run this check: {value}" if kind == "check" else f'in the words of the agent: "{value}"'


def states(root, req: dict) -> list[str]:
    """allowed, refused or open for each item, as TaskRail would decide now."""
    return [s for s, _ in _states(root, req)]


def _states(root, req: dict) -> list[tuple[str, str]]:
    """(state, how far a permission that is already there reaches) for each item."""
    try:
        rec = auth.stored(root)[0]
    except SystemExit:
        rec = {}
    try:
        found = auth.sources(root, req["task"])[0]
    except SystemExit:
        found = []
    answer = rec.get("answers", {}).get(req["id"], {})
    task = {"execution": {"budget": {k: req.get(k) for k in ("max_tokens", "max_minutes", "max_usd")}}}
    said, out, reach = auth.last_words(rec, req["task"]), [], []
    for n, (kind, value) in enumerate(req["items"], 1):
        entry, state, far = _entry(kind, value), "open", ""
        if n in answer.get("no", []) or (kind in ENFORCED and entry in rec.get("refused", [])):
            state = "refused"
        elif kind not in ENFORCED:
            state = {True: "allowed", False: "refused", None: "open"}[said.get(_text(kind, value, req))]
            far = "for this task" if state == "allowed" else ""
        else:
            for s in found:
                if (s["worker"] == value) if kind == "worker" else entry in s[kind + "s"]:
                    try:
                        auth._unchanged(s, entry)
                        if kind != "check":
                            auth._budget(s, task)
                        state = "allowed"
                        far = ("for this task" if s.get("task") else "for every task") + f" until {auth.day(s['expires'])}" + (", one start" if s.get("one_start") and kind != "check" else "")
                        break
                    except SystemExit:
                        pass
        out.append(state); reach.append(far)
    if any(s == "allowed" and k in ("worker", "command") for s, (k, _) in zip(out, req["items"])):  # who allowed the worker allowed it to work on the files
        out = ["allowed" if s == "open" and k in ("read", "change") else s for s, (k, _) in zip(out, req["items"])]
    return list(zip(out, reach))


def _duration(req: dict, days, each: bool) -> str:
    text = f"every task in this project, until {auth.day(time.time() + days * 86400)}" if days else f"this task only, for {TASK_DAYS} days (until {auth.day(time.time() + TASK_DAYS * 86400)}), also when the task was already verified"
    return text + ("; a worker for one start only, because you chose to be asked every time" if each else "")


def render(root, req: dict, how: str = "") -> str:
    """What the person reads before answering. how: the last lines, how to answer at this place."""
    try:
        each = bool(auth.stored(root)[0].get("ask_each"))
    except SystemExit:
        each = False
    marks = {"allowed": "  (already allowed {}: a yes changes nothing, a no ends it)", "refused": "  (you said no before; \"all\" leaves it out, only its number allows it)", "open": ""}
    out = [f"An agent asks for permission. Request {req['id']}", f"Project: {req['project']}", f'Task, in the words of the agent: "{req["goal"]}"']
    if req["estimate"]:
        out.append(f'Cost, in the words of the agent: "{req["estimate"]}"')
    out.append(f"Limit: no new worker start after {req['max_tokens']:,} reported tokens; a running one may go over.")
    out.append(money.limit_line(req.get("max_usd")))
    if req.get("max_usd") is not None:
        out += [f"  Number {n}: {money.told(auth.shlex.join(v) if k == 'worker' else v, k == 'worker')}" for n, (k, v) in enumerate(req["items"], 1) if k in ("worker", "command")]
    out.append("")
    for n, ((kind, value), (state, far)) in enumerate(zip(req["items"], _states(root, req)), 1):
        out.append(f" {n}. {_text(kind, value, req)}{'' if kind in ENFORCED else '  [CANNOT BE BLOCKED]'}{marks[state].format(far or 'with the worker')}")
    return "\n".join(out + [
        "",
        "If you say no: TaskRail does not start that worker or check. A no holds for every task of this project until you allow it yourself.",
        "CANNOT BE BLOCKED: the agent is told to wait for your answer and to respect a no, but TaskRail cannot stop it.",
        "A worker you allow can do whatever your user account can: files, network, other programs, also a check you refused. Only in a task with isolation is it held in the OpenShell sandbox; the checks never are.",
        f"A yes lasts for: {_duration(req, req['days'], each)}.",
        "A yes does not accept the result and does not approve merging or publishing.",
        "Withdraw later, in the project folder: taskrail authorize --revoke (a running worker is not stopped, changes stay)",
        *(["", how] if how else []),
    ])


def parse(text: str, count: int, before=()) -> tuple[set[int], int | None]:
    """before: numbers refused earlier; "all" does not include them, so that asking again cannot turn a no into a yes. Returns (allowed numbers, days: None as requested, 0 this task only). ValueError with a plain reason when it is not completely clear."""
    t = " ".join(text.lower().replace("\u2013", "-").split()).rstrip(".! ")
    days = None
    m = re.search(r"(?:^|[ ,;]+)for (?:([0-9]{1,4}) days?|(?:only )?this task(?: only)?)$", t)
    if m:
        t, days = t[:m.start()], int(m[1]) if m[1] else 0
        if m[1] and not 1 <= days <= 365:
            raise ValueError("The number of days must be 1 to 365.")
    everything = set(range(1, count + 1))

    def numbers(s):
        found, one = set(), r"(?:(?:numbers?|no\.|items?) ?|#)?[0-9]{1,3}(?: ?- ?[0-9]{1,3})?"
        if not re.fullmatch(rf"{one}(?:(?: ?[,;&] ?(?:and )?| and | ){one})*", s):  # every word must fit; "4 and" is not finished
            raise ValueError(f"'{s[:60]}' was not understood.")
        for r in re.finditer(r"([0-9]{1,3})(?: ?- ?([0-9]{1,3}))?", s):
            w, a, b = r[0], int(r[1]), int(r[2] or r[1])
            for n in (a, b):
                if n not in everything:
                    raise ValueError(f"There is no number {n}: the list has 1 to {count}.")
            if a > b:
                raise ValueError(f"'{w}' is not a range.")
            found |= set(range(a, b + 1))
        return found
    if t in ("all", "everything", "yes", "y"):
        return everything - set(before), days
    if t in ("none", "nothing", "no", "n"):
        return set(), days
    m = re.fullmatch(r"(?:all|everything|yes),? ?(?:except|but not|but|without)(?: for)? (.+)", t)
    return (everything - numbers(m[1]) - set(before) if m else numbers(t)), days


def pins(root, req: dict) -> dict:
    """Contents of the named programs and scripts, taken before the person is asked: a file changed while they read does not get through."""
    return {_entry(k, v): auth._pins(root, v if k == "worker" else auth._words(v), every=k == "worker") for k, v in req["items"] if k in ENFORCED}


def revision(root) -> str | None:
    return auth.previous(root)[2]


def _refused(root, req: dict) -> set[int]:
    return {n for n, s in enumerate(states(root, req), 1) if s == "refused"}


def _update(root, change, before="any") -> None:
    with auth.writing(root, before):
        try:
            rec = auth.stored(root)[0]
        except SystemExit:  # none yet: start with an empty one that has already ended. A damaged one may hold a no: leave it to the person
            if auth.path_for(root).exists():
                raise
            rec = {"version": auth.VERSION, "project": auth._project(root), "worker": None, "files": {}, "commands": [], "checks": [],
                   "max_tokens": auth.DEFAULT_MAX_TOKENS, "max_minutes": auth.DEFAULT_MAX_MINUTES, "expires": time.time()}
        change(rec)
        for k in auth.OPTIONAL:
            if k in rec and not rec[k]:
                del rec[k]
        auth.write(root, rec)


def _take_away(rec: dict, req: dict, no: set[int]) -> None:
    """Out of every permission of this project, not only out of this request: another task must not bring it back, and neither must a later,
    shorter yes."""
    for n in no:
        kind, value = req["items"][n - 1]
        if kind not in ENFORCED:
            continue
        entry, kept = _entry(kind, value), False
        for g in (rec, *(a["grant"] for a in rec.get("answers", {}).values() if a["grant"])):
            if kind == "worker":
                if g["worker"] and not kept:  # the first one is the one for all tasks
                    kept, rec["known_worker"], rec["known_files"] = True, g["worker"], g["files"].get(entry, {})
                elif not rec.get("known_worker"):
                    rec["known_worker"] = value
                g["worker"] = None
            else:  # the same command line as a worker and as a check: a no means both
                g.update(commands=[c for c in g["commands"] if c != entry], checks=[c for c in g["checks"] if c != entry])
            g["files"].pop(entry, None)
        rec["refused"] = [*(c for c in rec.get("refused", []) if c != entry), entry]


def record(root, req: dict, yes: set[int], days: int | None, files: dict, by: str = "in a terminal", before="any") -> None:
    """A person's complete answer: what is not in `yes` is refused. What was allowed already stays exactly as it is, unless the person named a
    number of days. before: revision() when the list was shown; the answer does not count for a record that changed since."""
    items = req["items"]
    no = set(range(1, len(items) + 1)) - yes
    typed = bool(days)
    days = req["days"] if days is None else days or None
    seen: dict = {}
    for n, (k, v) in enumerate(items, 1):
        if k in ENFORCED and seen.setdefault(_entry(k, v), (n, n in yes))[1] != (n in yes):
            raise ValueError(f"Numbers {seen[_entry(k, v)][0]} and {n} are the same command line: say yes or no to both.")
    st = states(root, req)
    chosen = [items[n - 1] for n in sorted(yes) if items[n - 1][0] in ENFORCED and (typed or st[n - 1] != "allowed")]

    def change(rec):
        now = time.time()
        _take_away(rec, req, no)
        entries = [_entry(k, v) for k, v in chosen]
        rec["refused"] = [c for c in rec.get("refused", []) if c not in entries]
        g = None
        if chosen:
            g = {"id": uuid.uuid4().hex, "worker": next((v for k, v in chosen if k == "worker"), None), "commands": [v for k, v in chosen if k == "command"], "checks": [v for k, v in chosen if k == "check"],
                 "files": {e: files[e] for e in entries}, "max_tokens": req["max_tokens"], "max_minutes": req["max_minutes"], "expires": now + (days or TASK_DAYS) * 86400,
                 "task": None if days else req["task"], "one_start": bool(rec.get("ask_each")) and any(k != "check" for k, _ in chosen),
                 **({"max_usd": req["max_usd"]} if days and req.get("max_usd") else {})}  # later tasks: an agent cannot leave the limit out or raise it. This task's own limit only a person can change
        answers = rec.setdefault("answers", {})
        for rid in [r for r, a in answers.items() if now - a["at"] > 30 * 86400 and all(yes for yes, _ in a["told"].values()) and not (a["grant"] and now < a["grant"]["expires"])]:
            del answers[rid]
        answers[req["id"]] = {"task": req["task"], "at": now, "yes": sorted(yes), "no": sorted(no), "grant": g,
                              "by": by,
                              "told": {_text(k, v, req): [n in yes, now] for n, (k, v) in enumerate(items, 1) if k not in ENFORCED}}
    _update(root, change, before)


def refuse(root, req: dict, numbers) -> None:
    """A "no" the agent heard in the chat. It only takes away, so the agent may pass it on."""
    no = set(numbers)
    if not no or not no <= set(range(1, len(req["items"]) + 1)):
        raise SystemExit(f"refuse needs numbers from 1 to {len(req['items'])}. Nothing was changed.")

    def change(rec):
        _take_away(rec, req, no)
        a = rec.setdefault("answers", {}).setdefault(req["id"], {"task": req["task"], "at": time.time(), "yes": [], "no": [], "grant": None, "by": "in the chat (a no only)", "told": {}})
        a.update(yes=sorted(set(a["yes"]) - no), no=sorted(set(a["no"]) | no))
        a["told"].update({_text(k, v, req): [False, time.time()] for n, (k, v) in enumerate(req["items"], 1) if n in no and k not in ENFORCED})
    _update(root, change)


def withdraw(root, rid: str) -> int:
    def change(rec):
        if not (rec.get("answers", {}).get(rid) or {}).get("grant"):
            raise SystemExit(f"Request {rid} gave no permission in this project. Nothing was changed.")
        rec["answers"][rid].update(grant=None, yes=[])
    _update(root, change)
    print(f"Withdrawn: what you allowed in request {rid}. Other permissions are unchanged; see taskrail authorize --show")
    return 0


def answer_in_terminal(root, rid: str) -> int:
    boundary.require_authority("taskrail authorize")
    req = read(root, rid)
    files, before = pins(root, req), revision(root)
    print(render(root, req, HOW_TO_ANSWER) + "\n")
    if not (sys.stdin and sys.stdin.isatty()):
        print("No terminal to answer in, so nothing was changed. A person must run this command in a terminal.")
        return 2
    for _ in range(3):
        text = auth.ask("Allow which? ")
        if not text:
            break
        try:
            yes, days = parse(text, len(req["items"]), _refused(root, req))
            record(root, req, yes, days, files, before=before)
        except ValueError as exc:
            print(f"{exc} Nothing was changed yet. {HOW_TO_ANSWER}")
            continue
        print("Recorded. " + summary(root, req) + "\nTell the agent that you answered.")
        return 0
    print("Nothing was changed.")
    return 1


def summary(root, req: dict) -> str:
    st = states(root, req)
    pick = lambda s: ", ".join(str(n) for n, x in enumerate(st, 1) if x == s)  # noqa: E731
    return "; ".join(f"{name}: {pick(s)}" for name, s in (("Allowed", "allowed"), ("Refused", "refused"), ("Not answered", "open")) if pick(s)) + "."


def for_agent(root, req: dict, asked: str = "") -> str:
    """The result, item by item, and what the agent does next."""
    st = states(root, req)
    out = [f"Request {req['id']} for task {req['task']}: {summary(root, req)}"]
    out += [f" {n}. {s}: {_text(k, v, req)}{'' if k in ENFORCED else ' [TaskRail cannot block this]'}" for n, ((k, v), s) in enumerate(zip(req["items"], st), 1)]
    try:
        by = auth.stored(root)[0].get("answers", {}).get(req["id"], {}).get("by")
    except SystemExit:
        by = None
    if asked or by:
        out.append(asked or f"The user answered {by}.")
    if "refused" in st:
        out.append("Refused items: do not do them, not in another way either, and do not ask again. Go on with the allowed ones, and name in your report what was left out.")
    if any(s == "refused" and k == "check" for s, (k, _) in zip(st, req["items"])):
        out.append("A refused check does not run, so TaskRail will not call the result verified. The other checks still run: report their results and name the one that was left out.")
    blocked = [n for n, ((k, _), s) in enumerate(zip(req["items"], st), 1) if s == "open" and k in ENFORCED]
    chat = [n for n, ((k, _), s) in enumerate(zip(req["items"], st), 1) if s == "open" and k == "other"]
    if blocked:
        out.append(f"Waiting for the user: {', '.join(map(str, blocked))}. TaskRail starts none of these before a person allows it. Show the user the list below with its numbers. "
                   f"For a yes they run this in their own terminal, in the folder {req['project']}:\n  taskrail authorize --request {req['id']}\n"
                   "You cannot pass on a yes. Never run that command yourself. Then call taskrail_permission with this `request` to read the answer.")
    elif chat:
        out.append(f"Ask the user in the chat about {', '.join(map(str, chat))}; without a yes, leave it out. Show the list below.")
    elif not any(s == "allowed" and k in ("worker", "command") for s, (k, _) in zip(st, req["items"])):
        out.append("No worker is allowed, so TaskRail cannot do this task. Tell the user; do not do the work without TaskRail unless they agree.")
    else:
        out.append("No further question is needed. Go on: taskrail_do with this task_id (or taskrail_run, then taskrail_proof).")
    if "open" in st:
        out.append('When the user says no to a number in the chat ("everything except number 4"), call taskrail_permission with this `request` and `refuse` ([4]) before you start anything. '
                   "Items that are already allowed need no further yes.")
        out.append("---- for the user ----\n" + render(root, req, f"""To answer, run this in your own terminal, in the folder {req['project']}:
  taskrail authorize --request {req['id']}
Then type: all, none, 1,3 or: all except 4. A yes typed in the chat does not count for a worker or check; a no does.""" if blocked else "Answer in the chat: yes or no for each open number."))
    return "\n".join(out)
