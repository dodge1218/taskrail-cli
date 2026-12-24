"""Context architectures for long-horizon work on the Anthropic Messages API (experiment 2). Standard library only.

Modes (selected by `--mode` in taskrail.router):
  long     the accumulated project history is part of the first user message and stays in context for the whole run (the baseline
           a long-running agent session pays for: every call re-processes it, at the cache-read rate when the cache holds)
  compact  like `long`, plus ORDINARY compaction: when a call's input exceeds --compact-at tokens, one extra model call writes a
           summary and the conversation restarts from task + summary (the history is then only what the summary kept)
  bounded  the history is NOT in the prompt. A deterministic coordinator splits the task into its numbered steps; each step runs as a
           fresh bounded-context node whose prompt is assembled by code (taskrail.context): task goal, the step, a small state
           record from earlier nodes, and retrieved history chunks within a token budget. A node can recall() more, or escalate();
           an escalation re-runs the node with a larger view (level 1: bigger budget plus a record index; level 2: the full history).
           With --guarded-nodes, run_plan is offered only to mechanical (run/verify) nodes, so its overhead is not paid elsewhere.

Every model call (nodes, recalls are code-only but counted, compaction, escalated re-runs) goes through Agent.call, so tokens, cache
reads/writes, USD and the budget guards are the same as for any other router run. Per-call accounting is written to --stats-file.
"""
from __future__ import annotations

import hashlib, json, os, pathlib, re

from . import context, interrupts
from .router import GUARDED_PROMPT, PLAN_TOOL, SYSTEM_PROMPT, TOOLS, _text, key_names

RECALL = {"type": "function", "name": "recall",
          "description": "Look up more project history. recall(query='words about what you need') or recall(ref='c:abcd1234' or 'ADR-017'). "
                         "Returns matching records from the project's accumulated decisions, incidents and session notes.",
          "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "ref": {"type": "string"}}}}
ESCALATE = {"type": "function", "name": "escalate",
            "description": "Give up this step because you lack information that you cannot get with recall or the file tools. "
                           "A larger context will be assembled and the step re-run. Say exactly what is missing.",
            "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}
NODE_PROMPT = (" You are one node of a larger task: do only your step, using the project history shown to you (it was selected by code and "
               "may be incomplete: use recall for anything you need to know about earlier decisions, incidents or constraints before you "
               "act on a guess). Earlier steps' file edits are already on disk.")
MECH = re.compile(r"^\s*(re-?run|run|execute|verify|confirm)\b", re.I)
BUDGETS = {0: 5000, 1: 16000}
NODE_TURNS = 12
SKIP_DIRS = {".git", "__pycache__", ".venv", "history"}


def split_task(task):
    """goal = text before the first numbered item; steps = numbered items (with continuation lines). No model involved."""
    goal, steps, cur = [], [], None
    for ln in task.splitlines():
        m = re.match(r"^\s*(\d+)[.)]\s+(.*)", ln)
        if m:
            cur = [m.group(2)]
            steps.append(cur)
        elif cur is not None and ln.strip():
            cur.append(ln.strip())
        elif cur is None:
            goal.append(ln)
    return "\n".join(goal).strip(), [" ".join(s) for s in steps]


def history_text(root, rel):
    base = pathlib.Path(root) / rel
    parts = [f"=== {p.relative_to(root).as_posix()} ===\n{p.read_text(encoding='utf-8', errors='replace').strip()}" for p in sorted(base.rglob("*.md"))]
    return "\n\n".join(parts)


def tree(root):
    out = {}
    for p in sorted(pathlib.Path(root).rglob("*")):
        if p.is_file() and not (set(p.relative_to(root).parts) & SKIP_DIRS) and p.suffix in (".py", ".json", ".md", ".txt", ".csv"):
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
    return out


def _ctx(ag, msgs):
    return len(ag.system_text) + len(json.dumps(msgs))


def _exec_uses(ag, uses, stop_reason, handlers):
    results = []
    for u in uses:
        name, args = u["name"], u.get("input") or {}
        if stop_reason == "max_tokens" or u.get("_truncated"):
            res = "ERROR: your tool arguments were cut off (too long). Write the file in smaller parts with append=true."
        elif name in handlers:
            res = handlers[name](args)
        else:
            res = ag.tool(name, args)
        ag.note({"tool": name, "args": args, "result": res[:300]})
        results.append({"type": "tool_result", "tool_use_id": u["id"], "content": res})
    return results


def _write_stats(ag, a, stats):
    if isinstance(stats.get("seen_chunks"), set):
        stats["seen_chunks"] = sorted(stats["seen_chunks"])
    stats["calls"] = ag.call_log
    stats["used"] = ag.used
    if getattr(a, "stats_file", None):
        pathlib.Path(a.stats_file).write_text(json.dumps(stats), encoding="utf-8")


def run(ag, a, task):
    root = ag.root
    rel = a.history_dir or "docs/history"
    stats = {"mode": a.mode, "history_dir": rel, "nodes": [], "compactions": [], "recalls": 0, "escalations": 0}
    try:
        if a.mode == "incremental":
            rc = run_incremental(ag, a, task, context.Store.from_dir(root, rel), stats)
        elif a.mode in ("long", "compact"):
            rc = run_long(ag, a, task, history_text(root, rel), stats)
        else:
            rc = run_bounded(ag, a, task, context.Store.from_dir(root, rel), stats)
    except OverflowError as ex:
        print(f"STOPPED: {ex}")
        stats["stopped"] = str(ex)
        rc = 3
    _write_stats(ag, a, stats)
    return rc


def _turns(a):
    """These modes need more turns than the general default, but a limit the caller typed is kept."""
    return a.max_turns if getattr(a, "max_turns_given", False) else max(a.max_turns, 40)


def run_long(ag, a, task, hist, stats):
    ag.tools, ag.guarded = list(TOOLS), False
    ag.system_text = SYSTEM_PROMPT
    head = ("PROJECT MEMORY (accumulated history of this project from earlier sessions: decisions, incidents, handoff notes, tickets):\n\n"
            + hist + "\n\n=== END OF PROJECT MEMORY ===\n\nCURRENT TASK:\n")
    msgs = [{"role": "user", "content": head + task}]
    last_in = 0
    for turn in range(_turns(a)):
        if a.mode == "compact" and last_in > a.compact_at and turn:
            ag.tag = "compact"
            ask = msgs + [{"role": "user", "content": "STOP using tools. Write a compact continuation summary of this session for yourself so work can resume from a "
                           "fresh context: the task state, what is done, files changed, constraints and decisions you rely on, and what remains. Max 600 words."}]
            d = ag.call(ask, None, _ctx(ag, ask))
            summ = _text(d)
            stats["compactions"].append({"turn": turn, "summary_chars": len(summ), "input_before": last_in, "summary": summ})
            msgs = [{"role": "user", "content": "CURRENT TASK:\n" + task + "\n\n[Context was compacted. Summary of the session so far:]\n" + summ}]
        ag.tag = "turn"
        d = ag.call(msgs, None, _ctx(ag, msgs))
        last_in = ag.call_log[-1]["input"]
        msgs.append({"role": "assistant", "content": d.get("content", [])})
        uses = [b for b in d.get("content", []) if b.get("type") == "tool_use"]
        if d.get("stop_reason") == "refusal":
            print("REFUSED"); return 1
        if not uses:
            print(_text(d)); return 0
        msgs.append({"role": "user", "content": _exec_uses(ag, uses, d.get("stop_reason"), {})})
    print("TURN LIMIT"); return 3


def run_bounded(ag, a, task, store, stats):
    goal, steps = split_task(task)
    if not steps:
        steps = [task]
        goal = ""
    goal = goal[:1400]
    state, seen_all = context.State(), set()
    for n, step in enumerate(steps, 1):
        mech = bool(MECH.match(step)) and a.guarded_nodes
        level, note, before = 0, "", tree(ag.root)
        while True:
            node = {"step": n, "level": level, "mechanical": mech, "calls": 0, "recalls": 0, "shown": [], "fetched": [], "end": ""}
            call0 = len(ag.call_log)
            outcome, text = run_node(ag, a, goal, step, n, len(steps), store, state, level, mech, node, note)
            node["calls"] = len(ag.call_log) - call0
            node["input_per_call"] = [c["input"] for c in ag.call_log[call0:]]
            node["end"] = outcome
            stats["nodes"].append(node)
            stats["recalls"] += node["recalls"]
            seen_all |= set(node["shown"]) | set(node["fetched"])
            if outcome == "escalate" and level < 2:
                stats["escalations"] += 1
                level, note = level + 1, f"A previous attempt at this step escalated: {text}. Earlier edits may already be on disk; check before redoing."
                continue
            break
        after = tree(ag.root)
        changed = sorted(k for k in after if after.get(k) != before.get(k))
        state.add(n, (text or f"[{outcome}]") + (f"\nfiles changed: {', '.join(changed)}" if changed else ""))
    stats["seen_chunks"] = sorted(seen_all)
    print("\n".join(f"step {n}: {t[:200]}" for n, t in state.items))
    return 0


def run_node(ag, a, goal, step, n, N, store, state, level, mech, node, note):
    ag.tools = TOOLS + [RECALL, ESCALATE] + ([PLAN_TOOL] if mech else [])
    ag.guarded = mech
    ag.system_text = SYSTEM_PROMPT + NODE_PROMPT + (GUARDED_PROMPT if mech else "")
    seen = set()
    if level >= 2:
        view, shown = "FULL PROJECT HISTORY:\n" + "\n\n".join(f"[{c.id} {c.path}]\n{c.text.strip()}" for c in sorted(store.chunks.values(), key=lambda c: c.path)), []
        node["shown"] = list(store.chunks)
    else:
        query = step  # retrieval is driven by the active step only (a goal prefix swamped short steps in the first smoke run)
        view, shown, _ = context.assemble(store, query, BUDGETS[level])
        node["shown"] = shown
        seen = set(shown)
        if level == 1:
            view += "\n\nINDEX OF ALL HISTORY RECORDS:\n" + "\n".join(store.index_lines())
    user = (f"OVERALL GOAL (orientation only; do just your step):\n{goal or '(see step)'}\n\nYOUR STEP {n} of {N}: {step}\n\n"
            f"STATE FROM EARLIER STEPS:\n{state.view(step)}\n\nRELEVANT PROJECT HISTORY (selected by code):\n{view}\n\n"
            + (note + "\n\n" if note else "")
            + "When finished, reply with 2-5 lines: what you did, files touched, which history constraints you applied.")

    def recall(args):
        node["recalls"] += 1
        if args.get("ref"):
            c = store.get(args["ref"])
            if not c:
                return "no such record"
            node["fetched"].append(c.id)
            return f"[{c.id} {c.path}]\n{c.text}"
        body, shown2, _ = context.assemble(store, args.get("query") or "", 4000, seen=seen)
        node["fetched"] += shown2
        seen.update(shown2)
        return body or "nothing more found"

    esc = {}

    def escalate(args):
        esc["reason"] = str(args.get("reason", ""))[:300]
        return "escalating"

    msgs = [{"role": "user", "content": user}]
    for turn in range(NODE_TURNS):
        ag.tag = f"node{n}.L{level}"
        d = ag.call(msgs, None, _ctx(ag, msgs))
        msgs.append({"role": "assistant", "content": d.get("content", [])})
        uses = [b for b in d.get("content", []) if b.get("type") == "tool_use"]
        if not uses:
            return "done", _text(d)
        msgs.append({"role": "user", "content": _exec_uses(ag, uses, d.get("stop_reason"), {"recall": recall, "escalate": escalate})})
        if esc:
            return "escalate", esc["reason"]
    return "turn_limit", ""


# ---------------------------------------------------------------------------------------------------------------------------------
# incremental mode (experiment 3): ONE append-only conversation for the whole task. The project history is not in the prompt; the
# coordinator (deterministic code) delivers it as deltas: each group of steps arrives with the history chunks relevant to it that
# have not been shown yet. The model advances the state machine with the step_done tool (no extra call at a boundary, the next
# group arrives in that tool's result). Append-only = the cached prefix stays valid (cache-aware assembly).
# ---------------------------------------------------------------------------------------------------------------------------------
STEP_DONE = {"type": "function", "name": "step_done",
             "description": "Call when the current group of steps is complete (you may batch it with your last tool calls). summary = 1-3 lines: what you did and which "
                            "history constraints you applied. The result brings the next group of steps and the history relevant to it.",
             "parameters": {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}}
INC_PROMPT = (" The task arrives in groups of steps, each with project-history excerpts selected by code (they may be incomplete: use recall for anything "
              "about earlier decisions, incidents or constraints that you need before acting on a guess). Work through the current group, then call step_done. "
              "Earlier edits are on disk. After the last group, reply with a short final report.")
GROUP_MAX = 3
DELTA_BUDGET = 6000
WIDE_BUDGET = 24000
REBUILD_AT = 70000  # real input tokens; above this the conversation is rebuilt deterministically from state
IDENT = re.compile(r"\b(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)|\b([A-Z][A-Z0-9_]{3,})\b")


def working_set_terms(root, files, limit=24):
    """Dependency-aware query terms: module stems and identifiers of files the agent has touched (code only)."""
    terms = []
    for f in sorted(files):
        p = pathlib.Path(root) / f
        terms.append(p.stem)
        if p.suffix == ".py" and p.is_file():
            for m in IDENT.finditer(p.read_text(encoding="utf-8", errors="replace")):
                terms.append(m.group(1) or m.group(2))
    seen, out = set(), []
    for t in terms:
        if t.lower() not in seen and not t.startswith("test"):
            seen.add(t.lower())
            out.append(t)
    return out[:limit]


def group_steps(store, steps):
    """Adaptive grouping: a step joins the current group if it is mechanical (run/verify) or its top-5 retrieved records overlap the
    group's (same working set), up to GROUP_MAX steps. Deterministic, no model."""
    tops = [{c.doc for c in store.search(s, k=5)} for s in steps]
    groups = []
    for i, s in enumerate(steps):
        if groups and len(groups[-1]) < GROUP_MAX and (MECH.match(s) or (tops[i] & set().union(*(tops[j] for j in groups[-1])))):
            groups[-1].append(i)
        else:
            groups.append([i])
    return groups


def run_incremental(ag, a, task, store, stats):
    goal, steps = split_task(task)
    if not steps:
        goal, steps = "", [task]
    groups = group_steps(store, steps)
    stats.update(seen_chunks=None, groups=groups, rebuilds=0, step_done_calls=0, forced_advances=0, wide_deliveries=0, delivered=[])
    ag.tools, ag.guarded = TOOLS + [RECALL, ESCALATE, STEP_DONE], False
    ag.system_text = SYSTEM_PROMPT + INC_PROMPT
    seen, touched, summaries, gi = set(), set(), [], 0
    stats["seen_chunks"] = seen
    base = tree(ag.root)

    def deliver(budget, extra_query=""):
        gsteps = [steps[i] for i in groups[gi]]
        q = " ".join(gsteps) + " " + extra_query + " " + " ".join(working_set_terms(ag.root, touched))
        body, shown, _ = context.assemble(store, q, budget, seen=seen)
        seen.update(shown)
        stats["delivered"].append({"group": gi, "chunks": shown, "budget": budget})
        return body or "(no additional history records matched)"

    def group_msg(first):
        lines = "\n".join(f"  step {i + 1}: {steps[i]}" for i in groups[gi])
        pre = f"OVERALL GOAL:\n{goal or '(see steps)'}\n\n" if first else ""
        return (f"{pre}CURRENT GROUP {gi + 1} of {len(groups)}:\n{lines}\n\nPROJECT HISTORY RELEVANT TO THIS GROUP (selected by code, new records only):\n{deliver(DELTA_BUDGET)}")

    def doc_catalog():  # one line per record (id: title): content-addressed references the model can fetch with recall(ref=...)
        return "\n".join(f"- {d}: {cs[0].heading[:80]}" for d, cs in sorted(store.by_doc.items()))

    def opening():
        m = group_msg(True)
        if getattr(a, "catalog", False):
            m += "\n\nCATALOG OF ALL PROJECT HISTORY RECORDS (id: title; fetch any record with recall(ref=<id>)):\n" + doc_catalog()
        return m

    watch = _Supervisor(ag, a, store, task, stats) if (getattr(a, "supervise", None) or getattr(a, "interrupts", False)) else None
    msgs = [{"role": "user", "content": opening()}]
    node = {"recalls": 0, "fetched": []}
    nudges = 0

    def recall(args):
        node["recalls"] += 1
        stats["recalls"] += 1
        if args.get("ref"):
            c = store.get(args["ref"])
            if not c:
                return "no such record"
            seen.add(c.id)
            node["fetched"].append(c.id)
            return f"[{c.id} {c.path}]\n{c.text}"
        body, shown, _ = context.assemble(store, args.get("query") or "", 4000, seen=set())
        seen.update(shown)
        node["fetched"] += shown
        return body or "nothing found"

    def escalate(args):  # selective escalation: a wider delta inside the same conversation (no restart, no full history)
        stats["escalations"] += 1
        stats["wide_deliveries"] += 1
        return f"Wider history view for your problem ({str(args.get('reason', ''))[:200]}):\n\n" + deliver(WIDE_BUDGET, str(args.get("reason", "")))

    state = {"advanced": False}

    def step_done(args):
        nonlocal gi
        stats["step_done_calls"] += 1
        summaries.append(f"group {gi + 1}: " + str(args.get("summary", ""))[:400])
        state["advanced"] = True
        after = tree(ag.root)
        touched.update(k for k in after if after.get(k) != base.get(k))
        note = None
        if watch:
            note, hold = watch.boundary(gi + 1 >= len(groups))
            if hold:
                state["advanced"] = False
                return note
        if gi + 1 >= len(groups):
            gi_done.append(True)
            return "All groups complete. Reply with a short final report and no tool calls."
        gi += 1
        return ("GROUP COMPLETE. " + (note + "\n\n" if note else "") + "NEXT:\n\n") + group_msg(False)

    gi_done = []
    handlers = {"recall": recall, "escalate": escalate, "step_done": step_done}
    for turn in range(_turns(a)):
        ag.tag = f"inc.g{gi}"
        d = ag.call(msgs, None, _ctx(ag, msgs))
        msgs.append({"role": "assistant", "content": d.get("content", [])})
        uses = [b for b in d.get("content", []) if b.get("type") == "tool_use"]
        if not uses:
            if gi_done:
                stats["final_text"] = _text(d)[:2000]
                print(_text(d)); return 0
            nudges += 1
            if nudges > 2:  # the model stopped without advancing: force the state machine forward (counted)
                stats["forced_advances"] += 1
                msgs.append({"role": "user", "content": "(coordinator) " + step_done({"summary": "[advanced by coordinator]"})})
                nudges = 0
                if gi_done:
                    continue
            else:
                msgs.append({"role": "user", "content": "Continue: finish the current group, then call step_done."})
            continue
        results = _exec_uses(ag, uses, d.get("stop_reason"), handlers)
        if watch:
            watch.note_events(uses, results)
            watch.after_turn(uses, results)
        msgs.append({"role": "user", "content": results})
        if ag.call_log[-1]["input"] > REBUILD_AT and not gi_done:  # deterministic selective reconstruction from state
            stats["rebuilds"] += 1
            files = sorted(k for k in tree(ag.root) if tree(ag.root)[k] != base.get(k))
            rb = (f"OVERALL GOAL:\n{goal}\n\nSTEPS DONE SO FAR:\n" + "\n".join(summaries) + f"\n\nFILES CHANGED SO FAR: {', '.join(files) or '(none)'}\n\n"
                  f"(The conversation was rebuilt from state to keep context small; edits are on disk.)\n\n" + "\n".join(f"  step {i + 1}: {steps[i]}" for i in groups[gi]) +
                  f"\n\nCURRENT GROUP {gi + 1} of {len(groups)}, history relevant to it:\n" + deliver(DELTA_BUDGET))
            msgs = [{"role": "user", "content": rb}]
    print("TURN LIMIT")
    return 3


REVIEW_SYSTEM = ("You are an independent reviewer. You did not write this work and you do not see the worker's reasoning. Judge only whether the work satisfies the task and the project "
                 "records given. First line exactly 'VERDICT: OK' or 'VERDICT: ISSUES'. After ISSUES give at most 6 short bullets, each naming the requirement or record it relies on and "
                 "the file it concerns. Do not rewrite code. Do not invent requirements that are not in the task or the records.")
SELF_REVIEW = ("Before finishing: re-read the task requirements one by one, compare your work with each, run the checks you rely on, and fix anything that does not hold. "
               "Then call step_done again.")
SUPERVISE = ("none", "self", "continuous", "periodic", "event", "adaptive")


def _run_cmd(root, cmd, timeout=40, scrub_names=()):
    import shlex, subprocess, sys
    from .shell import run_tree
    parts = shlex.split(cmd)
    if parts and parts[0] == "python":
        parts[0] = sys.executable
    from . import boundary
    env = boundary.child_env("tool", {k: v for k, v in os.environ.items() if k not in ("BENCH_CHECK_CMD",)}, scrub_names=scrub_names)
    env["PYTHONPATH"] = str(root)
    try:
        r = run_tree(parts, cwd=root, timeout=timeout, env=env)
        return r.returncode, (r.stdout + r.stderr)
    except (subprocess.TimeoutExpired, OSError) as ex:
        return 124, str(ex)


class _Supervisor:
    """One supervision layer, six policies (arms A-F of the unified experiment). Detection (interrupts.py) decides WHEN; the Allocator decides WHAT reasoning, WHO performs it,
    WHAT context it gets and HOW MUCH budget it may use; every intervention is logged with the verifier's before/after truth so its benefit is measured, not assumed.
    The reviewer is a separate Agent (own context and system prompt, no tools); its tokens are added to the same usage totals and charged to the lane budget."""

    def __init__(self, ag, a, store, task, stats):
        self.ag, self.a, self.store, self.task, self.stats = ag, a, store, task, stats
        self.mode = getattr(a, "supervise", None) or ("event" if getattr(a, "interrupts", False) else "none")
        self.holds, self.max_holds = 0, {"none": 0, "self": 1, "continuous": 1, "periodic": 1, "event": 1, "adaptive": 2}[self.mode]
        self.events, self.reviewers, self.n_reviews = [], {}, 0
        self.obls = interrupts.extract_obligations(store, ag.root) if self.mode in ("event", "adaptive") else []
        self.base_text = self._text(ag.root)
        cap = int(getattr(ag, "task_cap", 0) or getattr(a, "max_tokens", 0) or 6_000_000)
        self.budget = interrupts.BudgetNode("lane", cap, review_reserve=0.05)
        self.alloc = interrupts.Allocator(self.budget)
        self.exec = interrupts.Executive(self.budget)
        self.acc = interrupts.Accumulator()
        self.log_path = getattr(a, "interrupt_log", None)
        self.log = interrupts.OutcomeLog(self.log_path)
        self.th = interrupts.Thresholds(base=0.5, pinned={"template_nonconformance", "command_failing"})
        if getattr(a, "interrupt_priors", None):
            priors = json.loads(pathlib.Path(a.interrupt_priors).read_text(encoding="utf-8"))
            self.th.per.update({k: v for k, v in priors.items() if not self.th.is_pinned(k)})
        if self.mode == "adaptive" and self.log_path and pathlib.Path(self.log_path).exists():
            old = [json.loads(l) for l in pathlib.Path(self.log_path).read_text(encoding="utf-8").splitlines() if l.strip()]
            prior = interrupts.OutcomeLog()
            prior.rows = old
            self.th.adapt(prior.summary(), min_n=4)
        stats.update(interrupts=[], interventions=[], supervise=self.mode, truth_at_finish=[], review_tokens=0, review_calls=0)

    # ---- helpers
    @staticmethod
    def _text(root):
        out = {}
        for p in pathlib.Path(root).rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and ".venv" not in p.parts and p.suffix in (".py", ".md", ".json", ".txt"):
                try:
                    out[str(p.relative_to(root)).replace("\\", "/")] = p.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    pass
        return out

    def changed(self):
        now = self._text(self.ag.root)
        ch = tuple(sorted(k for k in now if now[k] != self.base_text.get(k)))
        add = {k: [l for l in now[k].splitlines() if l not in set(self.base_text.get(k, "").splitlines())] for k in ch}
        return ch, add, now

    def truth(self):
        """Verifier-only ground truth (the hidden acceptance check) used to LABEL interventions, never shown to the worker. (ok, violation tags)"""
        cmd = os.environ.get("BENCH_CHECK_CMD")
        if not cmd:
            return None, []
        import subprocess
        from . import boundary
        r = subprocess.run(cmd, shell=True, capture_output=True, text=True, errors="replace", cwd=self.ag.root, env=boundary.child_env("check"))
        return r.returncode == 0, re.findall(r"VIOLATION (\w+)", r.stdout)

    def note_events(self, uses, results):
        for u, r in zip(uses, results):
            c = str(r.get("content", ""))
            self.events.append({"name": u["name"], "input": u.get("input"), "err": c.startswith("ERROR") or "Traceback" in c[:2000] or "FAILED" in c[:2000]})

    def reviewer(self, tier):
        if tier not in self.reviewers:
            mk = getattr(self.ag, "make_reviewer", None)
            if mk:
                rv = mk(tier)
            else:
                import types
                from .router import Agent
                rv = Agent(types.SimpleNamespace(**{**vars(self.a), "tier": tier}))
            rv.tools, rv.guarded, rv.system_text = [], False, REVIEW_SYSTEM
            rv.used, rv.call_log = self.ag.used, self.ag.call_log  # one set of totals across ALL models; reviewer calls appear in the call log with a rev.* tag
            for k in ("reporter", "task_cap", "held"):  # and one usage report and one limit
                if hasattr(self.ag, k):
                    setattr(rv, k, getattr(self.ag, k))
            self.reviewers[tier] = rv
        return self.reviewers[tier]

    def review(self, tier, why, extra=""):
        ch, _, now = self.changed()
        files, budget = [], 6000
        for k in ch:
            body = now[k][:budget]
            files.append(f"--- {k} ---\n{body}")
            budget -= len(body)
            if budget <= 0:
                break
        q = self.task + " " + " ".join(ch)
        recs, _, _ = context.assemble(self.store, q, 2500)
        msg = ("TASK GIVEN TO THE WORKER:\n" + self.task + "\n\nFILES THE WORKER CHANGED (current content):\n" + ("\n".join(files) or "(none yet)") +
               "\n\nPROJECT RECORDS THAT MAY BE RELEVANT (selected by code):\n" + (recs or "(none)") + (("\n\n" + extra) if extra else "") +
               "\n\nReview the work now.")
        rv = self.reviewer(tier)
        before = (self.ag.used.get("tokens", 0), self.ag.used.get("usd", 0.0))
        rv.tag = "rev." + why
        d = rv.call([{"role": "user", "content": msg}], None, len(msg))
        out = _text(d)
        used = self.ag.used.get("tokens", 0) - before[0]
        self.n_reviews += 1
        self.stats["review_calls"] += 1
        self.stats["review_tokens"] += used
        try:
            self.budget.charge(used, "interrupt")
        except interrupts.OverBudget:
            pass
        ok = out.strip().upper().startswith("VERDICT: OK")
        return ok, out.strip()[:1500], used

    def record(self, kind, performer, truth_before, tokens, text, label=None):
        # the raw reviewer/detector text is preserved (bounded) so verdict accuracy can be graded afterwards instead of approximated from its length
        self.stats["interventions"].append(dict(kind=kind, performer=performer, truth_before=truth_before, tokens=tokens, label=label, delivered_chars=len(text), verdict=text[:4000],
                                                lane=getattr(self, "lane", "")))

    # ---- hooks
    def after_turn(self, uses, results):
        """continuous supervision: an independent review after every worker turn that did real work (capped)"""
        if self.mode != "continuous" or self.n_reviews >= 12 or not any(u["name"] in ("write_file", "run") for u in uses):
            return
        ok, text, used = self.review(self.alloc.cheap, "cont")
        self.record("review", self.alloc.cheap, None, used, text, "continuous")
        if not ok and results and isinstance(results[-1].get("content"), str):
            results[-1]["content"] += "\n\n[INDEPENDENT REVIEWER] " + text

    def boundary(self, final):
        """called when the worker says a group is done. Returns (text, hold)."""
        m = self.mode
        if m == "none":
            return (None, False) if not final else self._truth_only()
        truth_ok, tags = self.truth() if final else (None, [])
        if final:
            self.stats["truth_at_finish"].append(dict(ok=truth_ok, tags=tags, hold_no=self.holds))
        if self.holds >= self.max_holds and final:
            return None, False
        if m == "self":
            if not final:
                return None, False
            self.holds += 1
            self.record("self_review", "worker", truth_ok, 0, SELF_REVIEW)
            return SELF_REVIEW, True
        if m in ("continuous",):
            return None, False
        if m == "periodic":
            ok, text, used = self.review(self.alloc.cheap, "per")
            self.record("review", self.alloc.cheap, truth_ok, used, text, "periodic")
            if ok:
                return None, False
            msg = "INDEPENDENT REVIEWER (periodic):\n" + text
            if final:
                self.holds += 1
                return msg + "\n\nAddress these if they are real, then call step_done again.", True
            return msg, False
        if not final:
            return None, False
        return self.detect_and_allocate(truth_ok)

    def _truth_only(self):
        ok, tags = self.truth()
        self.stats["truth_at_finish"].append(dict(ok=ok, tags=tags, hold_no=0))
        return None, False

    def detect_and_allocate(self, truth_ok):
        ch, add, _ = self.changed()
        v = interrupts.RunView(run="inc", task=self.task, changed=ch, added=add, events=tuple(self.events), call_tokens=tuple(c["input"] for c in self.ag.call_log), done=True)
        sigs = (interrupts.d_obligation_untouched(v, self.obls) + interrupts.d_prohibited_changed(v, self.obls) + interrupts.d_template_nonconformance(v, self.obls) +
                interrupts.d_command_failing(v, self.obls, lambda c: _run_cmd(self.ag.root, c, scrub_names=key_names(self.ag))) + interrupts.d_unjustified_confidence(v))
        for sg in sigs:
            if sg.weight() >= self.th.get(sg.label):
                self.acc.add(sg)
        hot = self.acc.hot(self.th)
        acts = self.exec.decide(hot) if self.mode == "adaptive" else self.exec.decide(hot)[: 1 if hot else 1]
        if self.mode == "event":  # deterministic delivery only: no model-based action is ever executed
            acts = [x for x in acts if x.kind == "retrieve"] or [interrupts.Action("continue", "event mode executes retrieval only", [])]
        self.stats["interrupts"].append(dict(changed=list(ch), truth_ok=truth_ok, hot=[s.key for s in hot], actions=[x.kind for x in acts]))
        texts = []
        for act in acts:
            plan = self.alloc.plan(act)
            if plan.role == "deliver":
                sg = act.signals[0]
                kind = "format of the added lines does not match" if sg.source == "template_nonconformance" else ("output of a command the project says must pass" if sg.source == "command_failing" else
                       "no check was run after the last edit" if sg.source == "unjustified_confidence" else "a record forbids editing this file" if sg.source == "prohibited_changed" else "this file was not changed")
                texts.append(f"- [{sg.evidence[0] if sg.source != 'unjustified_confidence' else 'process'}] {' | '.join(map(str, sg.evidence[1:]))[:400]}  (signal: {kind})")
                self.budget.charge(plan.budget_tokens, "interrupt")
                self.record("retrieve", "code", truth_ok, plan.budget_tokens, texts[-1], sg.key)
            elif plan.role == "review":
                extra = "AUTOMATIC SIGNALS THAT TRIGGERED THIS REVIEW:\n" + "\n".join("- " + " | ".join(map(str, s.evidence)) for s in act.signals)
                ok, text, used = self.review(plan.performer, "sig", extra)
                texts.append(f"INDEPENDENT REVIEWER ({plan.performer}):\n{text}")
                self.record("review", plan.performer, truth_ok, used, text, act.signals[0].key)
            elif plan.role == "ask_human":
                self.stats["interrupts"][-1]["ask_human"] = plan.context["evidence"]
        for sg in hot:
            self.log.add(run=os.environ.get("BENCH_RUN", "?"), source=sg.label, key=sg.key, outcome=("true_positive" if truth_ok is False else "false_alarm" if truth_ok else "unknown"), cost=0)
        if not texts:
            return None, False
        self.holds += 1
        return ("BEFORE YOU FINISH: automatic checks found problems you may not have noticed:\n" + "\n".join(texts) +
                "\n\nIf your work already satisfies this, call step_done again unchanged. Otherwise fix it first, then call step_done."), True
