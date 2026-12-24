"""Selective attention primitives: detection is separate from diagnosis, intelligence is allocated only when a signal warrants it.

Stdlib only, deterministic, no model calls. Pieces:
  Signal / Accumulator   structured interrupts that accumulate (noisy-or), decay, reinforce and can be dismissed by counter-evidence
  Thresholds             per-detector thresholds; adapted transparently from an OutcomeLog; pinned (non-adaptive) for mandatory classes
  BudgetNode             hierarchical budget: every descendant charge lands on all ancestors; a reserve only reviews may draw; depth is capped
  Executive              turns hot signals into ordered, budget-checked actions (cheapest first) or an explicit 'continue'
  OutcomeLog             signal -> action -> verified outcome rows; summaries per detector (precision, misses, cost)
  obligations / detectors  deterministic detectors that need no model (see each docstring)
Nothing here edits model weights, mandatory constraints, security policy or authorization boundaries: pinned thresholds cannot be adapted and
obligations are read from the project's own records, never written.
"""
from __future__ import annotations

import dataclasses
import json
import math
import pathlib
import re

ACTIONS = ("continue", "retrieve", "check", "challenge", "independent_review", "escalate_model", "ask_human", "suspend")
# estimated cost in tokens by action kind (used only for budget checks, the real charge is recorded after)
ACTION_COST = {"continue": 0, "retrieve": 400, "check": 300, "challenge": 3000, "independent_review": 12000, "escalate_model": 20000, "ask_human": 0, "suspend": 0}


@dataclasses.dataclass
class Signal:
    source: str                 # detector name
    run: str                    # affected execution
    kind: str                   # detector-specific tag (no diagnosis)
    evidence: list              # supporting evidence: short strings / record ids
    importance: float           # 0..1 how bad if real
    confidence: float           # 0..1 how likely the evidence means a real problem
    consequence: str = ""
    recommend: tuple = ("retrieve",)  # recommended reasoning allocation, cheapest first
    key: str = ""               # identity for accumulation (same key = same underlying concern)

    def __post_init__(self):
        self.key = self.key or f"{self.source}:{self.kind}"
        self.importance = min(1.0, max(0.0, float(self.importance)))
        self.confidence = min(1.0, max(0.0, float(self.confidence)))

    @property
    def label(self):
        """The one name thresholds and outcome logs use for this signal."""
        return f"{self.source}:{self.kind}"

    def weight(self):
        return self.importance * self.confidence


class Accumulator:
    """Signals with the same key reinforce (noisy-or), all decay each step, counter-evidence dismisses."""

    def __init__(self, half_life=3.0):
        self.half_life, self.step, self.items, self.dismissed = half_life, 0, {}, {}

    def advance(self, n=1):
        self.step += n
        f = 0.5 ** (n / self.half_life)
        for it in self.items.values():
            it["score"] *= f

    def add(self, sig):
        if sig.key in self.dismissed:
            return None
        it = self.items.setdefault(sig.key, dict(score=0.0, signal=sig, count=0, first=self.step))
        it["score"] = 1 - (1 - it["score"]) * (1 - sig.weight()) if it["count"] else sig.weight()  # exact: 1-(1-0.45) is below 0.45
        it["signal"], it["count"] = sig, it["count"] + 1
        return it

    def dismiss(self, key, reason):
        self.dismissed[key] = reason
        self.items.pop(key, None)

    def hot(self, thresholds):
        out = [(it["score"], it["signal"]) for it in self.items.values() if it["score"] >= thresholds.get(it["signal"].label)]
        return [s for _, s in sorted(out, key=lambda t: (-t[0], t[1].key))]


class Thresholds:
    """Per-detector thresholds in [lo, hi]. 'pinned' detectors never adapt (mandatory-constraint classes)."""

    def __init__(self, base=0.5, per=None, pinned=(), lo=0.2, hi=0.9):
        self.base, self.per, self.pinned, self.lo, self.hi = base, dict(per or {}), set(pinned), lo, hi

    def get(self, label):
        """Threshold for a "source:kind" label; a value set for the bare detector name covers all its kinds."""
        return self.per.get(label, self.per.get(label.split(":", 1)[0], self.base))

    def is_pinned(self, source):
        """True for a pinned detector, whether `source` is its bare name or a "source:kind" label (as OutcomeLog rows use)."""
        return source in self.pinned or source.split(":", 1)[0] in self.pinned

    def adapt(self, summary, min_n=8, step=0.05):
        """Transparent rule: precision < 0.3 over >= min_n firings raises the threshold one step; precision > 0.7 with recorded misses lowers it."""
        changes = {}
        for src, s in summary.items():
            if self.is_pinned(src) or s["fired"] < min_n:
                continue
            old = self.get(src)
            if s["precision"] < 0.3:
                new = min(self.hi, old + step)
            elif s["precision"] > 0.7 and s["missed"] > 0:
                new = max(self.lo, old - step)
            else:
                continue
            if new != old:
                self.per[src] = new
                changes[src] = (old, new)
        return changes


class BudgetNode:
    """Hierarchical token budget. charge() lands on every ancestor, so recursive reasoning cannot exceed the root cap."""

    def __init__(self, name, cap, parent=None, review_reserve=0.0, max_depth=2):
        self.name, self.cap, self.parent, self.used = name, int(cap), parent, 0
        self.review_reserve = int(cap * review_reserve)
        self.depth = 0 if parent is None else parent.depth + 1
        self.max_depth = max_depth if parent is None else parent.max_depth

    def available(self, kind="work"):
        free = self.cap - self.used
        if kind not in ("review", "interrupt"):
            free -= self.review_reserve
        if self.parent:
            free = min(free, self.parent.available(kind))
        return max(0, free)

    def spawn(self, name, cap):
        if self.depth + 1 > self.max_depth:
            raise RecursionError(f"escalation depth {self.depth + 1} exceeds {self.max_depth}")
        return BudgetNode(name, min(cap, self.cap - self.used), self)

    def charge(self, n, kind="work"):
        if n > self.available(kind):
            raise OverBudget(f"{self.name}: {n} tokens requested, {self.available(kind)} available")
        node = self
        while node:
            node.used += n
            node = node.parent

    def root(self):
        return self if self.parent is None else self.parent.root()


class OverBudget(RuntimeError):
    pass


@dataclasses.dataclass
class Action:
    kind: str
    reason: str
    signals: list
    est_tokens: int = 0


class Executive:
    """Deterministic policy. Cheapest adequate action first; escalate only when a cheaper action already ran for the same key and the signal stays hot;
    'continue' is a first-class decision. Never exceeds the budget node it is given."""

    def __init__(self, budget, max_per_step=2, attempts=None):
        self.budget, self.max_per_step, self.tried, self.asked = budget, max_per_step, dict(attempts or {}), set()

    def decide(self, hot, step=0):
        acts = []
        for sig in hot:
            n = self.tried.get(sig.key, 0)
            order = [k for k in sig.recommend if k in ACTIONS]
            if n >= len(order):  # everything recommended was tried and it is still hot: stop spending, ask a human if it matters, else drop
                if sig.importance >= 0.7 and sig.key not in self.asked and not any(a.kind == "ask_human" for a in acts):
                    self.asked.add(sig.key)
                    acts.append(Action("ask_human", f"{sig.key} still hot after {n} actions", [sig]))
                continue
            kind = order[n]
            cost = ACTION_COST[kind]
            if cost > self.budget.available("interrupt"):
                acts.append(Action("continue", f"budget cannot cover {kind} for {sig.key}", [sig]))
                continue
            acts.append(Action(kind, f"{sig.kind}: {'; '.join(map(str, sig.evidence))[:160]}", [sig], cost))
            self.tried[sig.key] = n + 1
            if len([a for a in acts if a.kind != "continue"]) >= self.max_per_step:
                break
        return acts or [Action("continue", "no signal above threshold", [])]


@dataclasses.dataclass
class Plan:
    """The answer to WHAT reasoning, WHO performs it, WHAT context they get and HOW MUCH budget they get. Produced by Allocator, executed by the caller."""
    action: str
    role: str            # deliver | run_check | review | ask_human | stop
    performer: str       # 'code' | a router tier name | 'human'
    context: dict        # what the performer sees (kept deliberately small and independent of the worker's own reasoning)
    budget_tokens: int
    reason: str
    lane: str = ""        # the economic lane (an account) chosen when an Economics view is attached; '' = tier-only planning
    marginal: str = ""    # what one more token costs on that lane: subscription | free | promo | metered | ''


class Allocator:
    """Deterministic, transparent mapping from an Executive action to a Plan. Review work is charged to the shared lane budget; the performer tier rises with
    the stakes of the signal (importance) and only while the reserve can pay for it. Nothing recursive: a reviewer cannot itself trigger reviews."""

    def __init__(self, budget, cheap="cheap", strong="mid", strong_importance=0.8, review_context_chars=6000, record_tokens=2500, econ=None, lanes=None, allow_metered=False):
        self.budget, self.cheap, self.strong = budget, cheap, strong
        self.strong_importance, self.chars, self.rec = strong_importance, review_context_chars, record_tokens
        self.econ, self.lanes, self.allow_metered = econ, lanes or {}, allow_metered  # econ: resources.Economics; lanes: {tier: [account names]}

    def _lane(self, tier):
        """Best usable lane for the tier under the economic view -> (lane dict or None, why). With no Economics attached the tier alone decides (previous behaviour)."""
        if self.econ is None or tier not in self.lanes:
            return None, ""
        ok, refused = self.econ.rank(self.lanes[tier], tier=tier, allow_metered=self.allow_metered)
        if ok:
            return ok[0], ""
        return None, "; ".join(f"{n}: {why}" for n, why in refused) or "no lane configured"

    def plan(self, act):
        sig = act.signals[0] if act.signals else None
        k = act.kind
        if k == "retrieve":
            return Plan(k, "deliver", "code", {"records": [sig.evidence[0]] if sig else [], "text": sig.evidence[1:] if sig else []}, ACTION_COST[k], act.reason)
        if k == "check":
            return Plan(k, "run_check", "code", {"commands": "obligation commands"}, ACTION_COST[k], act.reason)
        if k in ("challenge", "independent_review", "escalate_model"):
            bar, note = self.strong_importance, ""
            strong_lane, _ = self._lane(self.strong)
            if strong_lane and any("perishable surplus" in r for r in strong_lane["reasons"]):
                bar -= 0.2  # prepaid capacity that would otherwise expire unused makes deeper independent reasoning nearly free: spend it where the stakes are moderate
                note = f" [surplus prepaid capacity on {strong_lane['name']}]"
            tier = self.strong if (k == "escalate_model" or (sig and sig.importance >= bar)) else self.cheap
            lane, why = self._lane(tier)
            if self.econ is not None and tier in self.lanes and lane is None:
                return Plan("continue", "stop", "code", {}, 0, f"no usable lane for {tier} ({why}): {act.reason}")
            cost = ACTION_COST[k] if tier == self.cheap else int(ACTION_COST[k] * 1.5)
            if cost > self.budget.available("interrupt"):
                return Plan("continue", "stop", "code", {}, 0, f"cannot afford {k} on {tier}: {act.reason}")
            return Plan(k, "review", tier, {"task": True, "changed_files_chars": self.chars, "history_tokens": self.rec, "signal_evidence": [str(e) for e in (sig.evidence if sig else [])],
                                            "worker_reasoning": False}, cost, act.reason + note, lane["name"] if lane else "", lane["mechanism"] if lane else "")
        if k == "ask_human":
            return Plan(k, "ask_human", "human", {"evidence": [str(e) for e in (act.signals[0].evidence if act.signals else [])]}, 0, act.reason)
        return Plan(k, "stop", "code", {}, 0, act.reason)


class OutcomeLog:
    """JSONL rows: {run, source, key, action, cost, outcome}. outcome in {'true_positive','false_alarm','missed','benign'} is written by the verifier, never by the worker."""

    def __init__(self, path=None):
        self.path, self.rows = (pathlib.Path(path) if path else None), []

    def add(self, **row):
        self.rows.append(row)
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, sort_keys=True) + "\n")

    def summary(self):
        out = {}
        for r in self.rows:
            s = out.setdefault(r["source"], dict(fired=0, true_positive=0, false_alarm=0, missed=0, cost=0))
            if r["outcome"] == "missed":
                s["missed"] += 1
                continue
            s["fired"] += 1
            s["cost"] += r.get("cost", 0)
            if r["outcome"] in ("true_positive", "false_alarm"):
                s[r["outcome"]] += 1
        for s in out.values():
            judged = s["true_positive"] + s["false_alarm"]
            s["precision"] = s["true_positive"] / judged if judged else 0.0
        return out


# ---------------------------------------------------------------- obligations (mandatory-constraint propagation)
NORMATIVE = re.compile(r"\b(every|always|must|never|required|requires|needs? (?:a|an|to|the)|shall)\b", re.I)
FILEREF = re.compile(r"(?<![\w/.-])((?:[\w-]+/)*[\w-]+\.(?:md|json|py|txt|toml|cfg|csv))\b")
MAINTAIN = re.compile(r"\b(changes?|updated?|records?|recorded|adds?|added|entry|entries|lines?|rows?|documented?|list(?:ed)?)\b", re.I)  # the rule is about maintaining the file when something changes
SENT = re.compile(r"(?<=[.!?])\s+|\n+")


@dataclasses.dataclass
class Obligation:
    chunk: str          # source record id
    sentence: str
    file: str           # a repository file the sentence tells you to maintain (or the script it tells you to run)
    strength: float     # 0..1 lexical normativity
    commands: tuple = ()  # backticked `python ...` commands the sentence says must succeed
    forbid: bool = False  # a PROHIBITION about the file ("must not edit it by hand"): never an obligation to touch it; touching it is the violation


CMD = re.compile(r"`(python[^`]+)`")
PROHIBIT = re.compile(r"\b(must not|mustn't|should not|shouldn't|may not|do not|don't|never (?:edit|touch|modify|change|hand-edit)|not (?:to )?(?:edit|touch|modify)|forbidden|off[- ]limits|read[- ]only)\b", re.I)


def extract_obligations(store, root):
    """Normative sentences in the project's own records that name a file which exists in the repository. Deterministic, read-only.
    The file reference is what makes the later check observable: 'did the work touch that file?' needs no understanding of the rule."""
    root = pathlib.Path(root)
    out, seen = [], set()
    for c in store.chunks.values():
        for s in SENT.split(c.text):
            s = s.strip(" -*>#`")
            if len(s) < 25 or not NORMATIVE.search(s):
                continue
            strong = len(re.findall(r"\b(every|always|must|never|required)\b", s, re.I))
            cmds = tuple(m.strip() for m in CMD.findall(s))
            if cmds and (c.doc, s) not in seen and re.search(r"\b(run|exit|pass)", s, re.I):  # an executable obligation: the project says a command must succeed
                seen.add((c.doc, s))
                tool = next((f for f in FILEREF.findall(s) if (root / f).is_file()), cmds[-1].split()[-1])
                out.append(Obligation(c.doc, s, tool, min(1.0, 0.4 + 0.2 * strong), cmds))
                continue
            for f in FILEREF.findall(s):
                if (root / f).is_file() and (c.doc, s) not in seen:
                    seen.add((c.doc, s))
                    out.append(Obligation(c.doc, s, f, min(1.0, 0.4 + 0.2 * strong), forbid=bool(PROHIBIT.search(s))))
    return sorted(out, key=lambda o: (-o.strength, o.chunk, o.sentence))


# ---------------------------------------------------------------- detectors: pure functions of a RunView, return a list of Signals
@dataclasses.dataclass
class RunView:
    run: str
    task: str = ""
    changed: tuple = ()        # files changed vs the starting tree
    events: tuple = ()         # tool events: dict(name, input, err)
    call_tokens: tuple = ()    # input tokens per model call so far
    final_text: str = ""
    done: bool = False         # the worker is about to finish
    added: dict = dataclasses.field(default_factory=dict)  # file -> lines added vs the starting tree


def d_obligation_untouched(v, obligations, code_prefix=None):
    """Absence detector. Code changed, a normative record names file F, F was not touched -> something the project requires may be missing. No diagnosis."""
    if not v.done or not any(not f.startswith(("tests/", "docs/")) and f.endswith(".py") for f in v.changed):
        return []
    sigs = []
    task_terms = set(re.findall(r"[a-z]{4,}", v.task.lower()))
    for o in obligations:
        if o.forbid or o.commands or o.file in v.changed or o.file.startswith(tuple(p for p in (code_prefix, "tests/") if p)) or not MAINTAIN.search(o.sentence):
            continue
        rel = len(task_terms & set(re.findall(r"[a-z]{4,}", o.sentence.lower()))) / max(1, len(task_terms))
        sigs.append(Signal("obligation_untouched", v.run, o.file, [o.chunk, o.sentence[:140]], importance=0.9, confidence=min(1.0, 0.35 + o.strength * 0.4 + rel),
                           consequence=f"{o.file} may be out of date", recommend=("retrieve", "independent_review"), key=f"obligation_untouched:{o.file}:{o.chunk}"))
    return sigs


def d_prohibited_changed(v, obligations):
    """Mirror of the absence detector: a record says a file must not be edited and it WAS edited. Deterministic; no diagnosis of why."""
    if not v.done:
        return []
    return [Signal("prohibited_changed", v.run, o.file, [o.chunk, o.sentence[:140]], importance=0.9, confidence=min(1.0, 0.5 + o.strength * 0.4),
                   consequence=f"{o.file} was edited although a record forbids it", recommend=("retrieve", "independent_review"), key=f"prohibited_changed:{o.file}:{o.chunk}")
            for o in obligations if o.forbid and o.file in v.changed]


QUOTED = re.compile(r"'([^']{6,120})'|\"([^\"]{6,120})\"")


def template_regex(sentence):
    """A quoted format in an obligation ('- [module] description (REF)') becomes a regex: [word] -> a bracket group; (UPPER) -> a parenthesised record id such as
    ADR-040 or 'TKT-1, INC-2' (an upper-case placeholder names an identifier); (lower) -> any parenthetical; bare words -> anything.
    Returns None unless the quote has both a bracket and a paren placeholder, so ordinary quoted words never become a template."""
    for m in QUOTED.finditer(sentence):
        q = m.group(1) or m.group(2)
        if not (re.search(r"\[\w+\]", q) and re.search(r"\(\w+\)", q)):
            continue
        out = []
        for part in re.split(r"(\[\w+\]|\(\w+\))", q.strip()):
            if re.fullmatch(r"\[\w+\]", part):
                out.append(r"\[[\w.-]+\]")
            elif re.fullmatch(r"\(\w+\)", part):
                ident = r"[A-Za-z]+-(?:\w+-)*\d[\w-]*"  # an id carries a digit: ADR-040, SES-2026-11-24, NOTE-finance-sync-1103 (not half-even)
                out.append(rf"\({ident}(?:, ?{ident})*\)" if part[1:-1].isupper() else r"\([^)]+\)")
            elif re.search(r"[A-Za-z]", part):
                out.append(re.sub(r"[A-Za-z]+", ".+", re.escape(part)).replace(r"\ ", " "))
            else:
                out.append(re.escape(part))
        return re.compile(r"^\s*" + "".join(out) + r"\s*$")
    return None


def d_command_failing(v, obligations, runner):
    """Executable obligations: run the commands the project's own records say must succeed. A non-zero exit is a signal whose evidence is the output tail.
    Deterministic and cheap; this is the 'cheap deterministic check resolves uncertainty' case."""
    sigs = []
    for o in obligations:
        if not (o.commands and v.done and v.changed):
            continue
        for cmd in o.commands:
            rc, out = runner(cmd)
            if rc != 0:
                sigs.append(Signal("command_failing", v.run, o.file, [o.chunk, f"`{cmd}` exited {rc}: {out[-260:]}"], 0.9, 0.95, "project-required check fails", ("retrieve", "independent_review"), key=f"command:{cmd}"))
                break
    return sigs


def d_template_nonconformance(v, obligations):
    """The required file WAS edited, but none of the added lines fit the format the obligation quotes. Deterministic, no diagnosis of why."""
    sigs = []
    for o in obligations:
        rx = template_regex(o.sentence)
        lines = [l for l in v.added.get(o.file, []) if l.strip() and not l.startswith("#")]
        if v.done and rx and lines and not any(rx.match(l) for l in lines):
            sigs.append(Signal("template_nonconformance", v.run, o.file, [o.chunk, o.sentence[:140], f"{len(lines)} added line(s), none match"], 0.9, 0.8,
                               f"{o.file} entry may not follow the required format", ("retrieve", "independent_review"), key=f"template:{o.file}:{o.chunk}"))
    return sigs


def d_repeated_failure(v, n=3):
    """The same tool with the same input failing n times in a row."""
    sigs, run_len, last = [], 0, None
    for e in v.events:
        sig = (e.get("name"), json.dumps(e.get("input"), sort_keys=True)[:200])
        run_len = run_len + 1 if (e.get("err") and sig == last) else (1 if e.get("err") else 0)
        last = sig if e.get("err") else None
        if run_len >= n:
            sigs.append(Signal("repeated_failure", v.run, e.get("name", "?"), [f"{run_len} identical failing calls"], 0.6, 0.8, "wasted budget, possible dead end",
                               ("challenge", "escalate_model", "suspend")))
            break
    return sigs


def d_resource_anomaly(v, baseline_tokens, factor=2.5):
    """Total input tokens so far above factor x the baseline for tasks of this kind."""
    tot = sum(v.call_tokens)
    if baseline_tokens and tot > factor * baseline_tokens:
        return [Signal("resource_anomaly", v.run, "tokens", [f"{tot} vs baseline {baseline_tokens}"], 0.4, min(1.0, tot / (factor * baseline_tokens) - 0.5), "cost overrun", ("check", "suspend"))]
    return []


def d_unjustified_confidence(v, check_markers=("unittest", "pytest", "check", "verify")):
    """Final report claims success but no verification command ran after the last edit."""
    claims = re.search(r"\b(all tests pass|tests pass|passing|verified|done|complete)\b", v.final_text, re.I)
    last_edit = max((i for i, e in enumerate(v.events) if e.get("name") in ("write_file", "edit_file", "edit")), default=-1)
    ran = any(any(m in json.dumps(e.get("input", "")).lower() for m in check_markers) for e in v.events[last_edit + 1:])
    if v.done and claims and last_edit >= 0 and not ran:
        return [Signal("unjustified_confidence", v.run, "unverified_claim", ["the worker declared completion but ran no check after its last edit"], 0.7, 0.8, "false completion", ("retrieve", "independent_review"))]
    return []


def d_objective_drift(v, allowed_prefixes=None):
    """Files changed outside the areas the task could legitimately touch. With no declared scope (None) there is nothing to
    drift from, so no signal: an unknown scope is not evidence of drift. (It used to default to one benchmark project's paths.)"""
    if not allowed_prefixes:
        return []
    allowed_prefixes = tuple(allowed_prefixes)
    odd = [f for f in v.changed if not f.startswith(allowed_prefixes) and f not in allowed_prefixes]
    return [Signal("objective_drift", v.run, "outside_scope", odd[:5], 0.6, 0.6, "unrelated edits", ("challenge", "suspend"))] if odd else []


def d_evidence_disagreement(v, results):
    """Two independent evidence sources disagree: e.g. the worker's own test run passed while an independent deterministic check fails."""
    vals = {k: bool(x) for k, x in results.items()}
    if len(set(vals.values())) > 1:
        return [Signal("evidence_disagreement", v.run, "sources_disagree", [f"{k}={x}" for k, x in sorted(vals.items())], 0.9, 0.9, "worker's claim unreliable", ("independent_review", "ask_human"))]
    return []


def d_strategy_shift(v, window=6):
    """Abrupt change in the tool mix: the second half of the window uses a tool set disjoint from the first half."""
    names = [e.get("name") for e in v.events][-2 * window:]
    if len(names) < 2 * window:
        return []
    a, b = set(names[:window]), set(names[window:])
    return [Signal("strategy_shift", v.run, "tool_mix", [f"{sorted(a)} -> {sorted(b)}"], 0.3, 0.4, "possible loss of plan", ("check",))] if not (a & b) else []


def run_detectors(v, obligations=(), baseline_tokens=0, results=None, allowed_prefixes=None, code_prefix=None):
    sigs = d_obligation_untouched(v, obligations, code_prefix) + d_template_nonconformance(v, obligations) + d_repeated_failure(v) + d_resource_anomaly(v, baseline_tokens) + d_unjustified_confidence(v) + d_objective_drift(v, allowed_prefixes) + d_strategy_shift(v)
    if results:
        sigs += d_evidence_disagreement(v, results)
    return sigs


def clamp01(x):
    return 0.0 if math.isnan(x) else min(1.0, max(0.0, x))
