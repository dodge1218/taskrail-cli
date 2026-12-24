"""Dollars of one task: the price of what its workers reported, and the limit `--max-usd`. Standard library only.

TaskRail never sees an invoice. A dollar amount here is always reported tokens x a price table, and it is shown with who pays for it:
  api           sent with an API key: the provider bills it; its invoice decides the exact amount
  subscription  covered by a subscription: no bill for these tokens; the amount is what they would cost at list price
  free          an account marked free
  unknown       a CLI that did not say how it is paid for
No price for the model, or no token count: the amount is not known. It is never shown as $0 and never guessed.

The amounts are kept in a second file next to the usage file, in whole micro-dollars, with the same rules as tokens (usagefile.py): workers add
up under a lock, reserve before they start, and a missing amount leaves a mark.
"""
from __future__ import annotations

import json, os, pathlib, re, shlex

try:
    from . import usagefile
except ImportError:  # loaded by path from usage_wrap.py run as a script
    import importlib.util
    _spec = importlib.util.spec_from_file_location("_taskrail_usagefile", pathlib.Path(__file__).with_name("usagefile.py"))
    usagefile = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(usagefile)

FILE = "usage_usd.json"
LIMIT = "TASKRAIL_MAX_USD"  # what is left of the task's dollar limit when a run starts
MIN_START_TOKENS = 5_000  # a CLI agent sends its own instructions and tool list first; one that cannot pay for this much input is not started
WHO = {"api": "billed to an API key; calculated from a price table, the provider's invoice decides",
       "subscription": "not billed: covered by a subscription; this is what the tokens would cost at list price",
       "free": "not billed: free account; this is what the tokens would cost at list price",
       "unknown": "list price; whether it was billed is not known",
       "mixed": "list price of several workers that are paid for in different ways",
       "worker": "as stated by the worker"}


def micro(usd):
    return int(round(float(usd) * 1e6))


def amount(text):
    """A dollar limit given on the command line (argparse type)."""
    v = float(text)
    if not 0 < v < 1e9:  # also refuses nan and inf
        raise ValueError
    return v


def usd(n):
    if n == 0:
        return "$0"
    return f"${n / 1e6:.4f}" if n < 1e6 else f"${n / 1e6:,.2f}"


def limit():
    """The dollars left for this run in micro-dollars, or None. An unreadable value counts as nothing left, not as no limit."""
    v = os.environ.get(LIMIT)
    if not v:
        return None
    try:
        return max(0, micro(v))
    except (ValueError, OverflowError):
        return 0


class Reporter(usagefile.Reporter):
    """The dollars of one worker; counts are micro-dollars."""
    WHAT, SHOW = "task dollar budget", staticmethod(usd)

    def __init__(self, usage_file):
        super().__init__(pathlib.Path(usage_file).with_name(FILE) if usage_file else None)

    def spent(self, dollars, billing, model=None):
        self.report({"tokens": micro(dollars), "billing": billing, **({"model": model} if model else {})})


# ---------------------------------------------------------------- prices
def price(model):
    """USD per 1M tokens {in, cached, cache_write, cache_write_1h, out} for exactly this model (a dated version of it included), or None.
    First the owner's table (usd_per_1m in router.json), then the reference list in audit.py, which says where its numbers come from."""
    try:
        home = pathlib.Path(os.environ.get("TASKRAIL_HOME") or pathlib.Path.home() / ".taskrail")
        own = json.loads((home / "router.json").read_text(encoding="utf-8")).get("usd_per_1m")
        own = own if isinstance(own, dict) else {}
    except (OSError, ValueError, AttributeError, RuntimeError):
        own = {}
    for table in (own, _reference()):
        for name in (model, re.sub(r"(\[1m\])?$", "", re.sub(r"-(20\d{6}|20\d\d-\d\d-\d\d)$", "", str(model)))):
            p = table.get(name)
            if isinstance(p, dict) and usagefile._number(p.get("in")):
                full = {"in": p["in"], "out": p.get("out"), "cached": p.get("cached", p.get("cache_read", p["in"])),
                        "cache_write": p.get("cache_write", p["in"] * 1.25), "cache_write_1h": p.get("cache_write_1h", p["in"] * 2)}
                if all(usagefile._number(v) and 0 <= v < 1e6 for v in full.values()):
                    return full
    return None


def kind(command):
    """When the dollar limit is checked for this worker, as far as its command line shows: "before" or "after" each model call, "turn" (when
    its turn has ended), or None: never."""
    if re.search(r"--format[ =]\W?(codex|openclaw)", command):
        return "turn"
    if re.search(r"usage[-_]wrap", command):
        return "after"
    return "before" if re.search(r"taskrail-router|taskrail[./\\]router", command) else None


def named_model(words, short=True):
    """The model a command line names, or None. short: `-m` means the model too, but not `python -m`, which names a module."""
    for i, word in enumerate(words):
        if word.startswith("--model="):
            return word[8:].rsplit("/", 1)[-1]
        if i + 1 == len(words) or word != "--model" and not (short and word == "-m"):
            continue
        py = max((j for j in range(i) if re.fullmatch(r"py(thon)?[\d.]*w?(\.exe)?", re.split(r"[\\/]", words[j])[-1].lower())), default=None)
        if word == "-m" and py is not None and not any(w in ("-m", "-c") or w.lower().endswith(".py") for w in words[py + 1:i]):
            continue
        return words[i + 1].rsplit("/", 1)[-1]
    return None


def limit_line(cap_usd):
    return "No dollar limit set." if cap_usd is None else f"Dollar limit for this task, all worker runs together, at list price: {usd(micro(cap_usd))}."


def told(command, agent=False):
    """For a person who decides about a worker: what the task's dollar limit does for it. agent: an OpenClaw agent call."""
    how, openclaw = "turn" if agent else kind(command), agent or bool(re.search(r"--format[ =]\W?openclaw", command))
    try:
        words = shlex.split(command.replace("\\", "/"))
    except ValueError:
        words = command.split()
    model = named_model(words, short=not openclaw)
    say = {"before": "the limit is checked before each model call if the router uses an API account. If it uses a CLI account, the check comes after a call or only when a turn ends, and it may go over.",
           "after": "the limit is checked after each model call; one call may go over, then the worker is stopped.",
           "turn": "this worker reports its cost only when its turn ends: a running one may go over; then the next start is refused.",
           None: "the limit CANNOT stop this program. If it reports no cost, the rest of the limit counts as used afterwards and the next start is refused."}[how]
    if how in ("turn", "after"):
        if model and not price(model):
            say += f" No price is known for model {model}, so TaskRail will not start it. Before you say yes, add the price to usd_per_1m in router.json."
        elif not model and openclaw:
            say += " Its model is known only after the first turn. If TaskRail has no price for it (usd_per_1m in router.json), the cost stays unknown and " + (
                "what was reserved for it counts as used." if "--max-usd" in command else "there is no second start.")
        elif not model:
            say += " The command names no model, so TaskRail will not start it: the agent must ask again with --model NAME in the command."
    return say


def _reference():
    try:
        from .audit import DEFAULT_PRICES
    except ImportError:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_taskrail_audit_prices", pathlib.Path(__file__).with_name("audit.py"))
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except ImportError:
            return {}
        DEFAULT_PRICES = mod.DEFAULT_PRICES
    return DEFAULT_PRICES


def cost(models, u):
    """USD of a usage payload (usage_wrap convention: `input` includes cache reads and writes), or None when a model has no price.
    Several models: the highest price of each kind, so the amount is not too low."""
    ps = [price(m) for m in models]
    if not ps or None in ps:
        return None
    p = {k: max(x[k] for x in ps) for k in ps[0]}
    w, r = u.get("cache_write", 0), u.get("cached", 0)
    w1 = min(u.get("cache_write_1h", 0), w)
    return (max(0, u["input"] - r - w) * p["in"] + r * p["cached"] + (w - w1) * p["cache_write"] + w1 * p["cache_write_1h"] + u["output"] * p["out"]) / 1e6


# ---------------------------------------------------------------- the dollars of a task (task["execution"]["money"])
def cap(ex):
    v = (ex.get("budget") or {}).get("max_usd")
    return None if v is None else micro(v)


def _of(ex):
    m = ex.setdefault("money", {"last_run": bool(ex.get("last_run"))})  # runs before the first count have an unknown price
    m["budget"] = {"max_tokens": cap(ex)}
    return m


def used(ex):
    """Micro-dollars counted against the limit: what is known, and for a call without a count what was reserved for it."""
    return int((ex.get("money") or {}).get("tokens_used", 0) or 0)


def left(ex):
    return None if cap(ex) is None else max(0, cap(ex) - used(ex))


def _read(folder, tokens, stopped):
    p = pathlib.Path(folder) / FILE
    got = usagefile.read(p, stopped=stopped)
    held = sum(max(0, usagefile._held(m) or 0) for m in usagefile._marks(p)) if pathlib.Path(folder).is_dir() else 0
    billing = None
    if got["status"] in ("measured", "partial"):
        billing = usagefile.load(p).get("billing")
        billing = billing if isinstance(billing, str) and billing in WHO else "unknown"
    elif got["status"] == "unreported" and not held and not usagefile.outstanding(p):
        try:
            own = usagefile.load(pathlib.Path(folder) / "usage.json").get("usd")
        except (OSError, ValueError, AttributeError, RecursionError):
            own = None
        if tokens["status"] == "measured" and tokens["tokens"] == 0 and own is None:
            got = {"status": "measured", "tokens": 0, "problem": None}  # no tokens, no cost
        elif tokens["status"] in ("measured", "partial") and usagefile._number(own) and 0 <= own < 1e9:
            got, billing = {"status": tokens["status"], "tokens": micro(own), "problem": None}, "worker"
    return got, held, billing


def book(ex, run_id, folder, tokens, stopped=False, interrupted=False):
    """Add the dollars of one run. With a limit, a cost that is unknown uses up what was reserved for it, or all that is left: a dollar limit
    that ignored unknown costs would be no limit."""
    m, limit_ = _of(ex), cap(ex)
    if m.get("usage_booked_run") == run_id:
        return None
    got, held, billing = _read(folder, tokens, stopped or interrupted)
    (usagefile.interrupted if interrupted else usagefile.book)(m, run_id, got, *([] if interrupted else [limit_]))
    before = int(m.get("tokens_used", 0) or 0)
    charge = 0 if limit_ is None or got["status"] not in ("unreported", "partial") else held  # the router reserves call by call, a CLI all that was left
    if got["status"] == "unreported" and limit_ is not None and not held:
        charge = max(0, limit_ - before)
    if charge:
        m["tokens_used"] = before + charge
        if interrupted:
            m["interrupted_usage"][run_id]["charged"] = charge  # its worker may live on and report what this stands for
    if billing and got["tokens"]:
        m["billing"] = billing if m.get("billing", billing) == billing else "mixed"
    return {**got, "billing": billing, "charged": charge}


def summary(ex):
    """For programs. usd is null when no amount is known; complete is false when it is a lower bound."""
    m = ex.get("money") or {}
    s = usagefile.summary(m)
    if not ex.get("money") and ex.get("last_run"):
        s.update(tokens=None, complete=False)
    return {"usd": None if s["tokens"] is None else round(s["tokens"] / 1e6, 6), "complete": s["complete"], "billing": m.get("billing"),
            "limit_usd": (ex.get("budget") or {}).get("max_usd"), "counted_against_limit_usd": round(used(ex) / 1e6, 6), "runs": s["runs"]}


def overrun(ex):
    """{"tokens": {used, limit}, "usd": {used, limit}} for each limit that is known to have been passed, or None."""
    out, tokens, t = {}, (ex.get("budget") or {}).get("max_tokens"), usagefile.summary(ex)["tokens"]
    if tokens is not None and t is not None and t > int(tokens):
        out["tokens"] = {"used": t, "limit": int(tokens)}
    d = summary(ex)["usd"]
    if cap(ex) is not None and d is not None and micro(d) > cap(ex):
        out["usd"] = {"used": d, "limit": cap(ex) / 1e6}
    return out or None


def overrun_text(ex):
    o = overrun(ex) or {}
    parts = [f"{o['tokens']['used']} of {o['tokens']['limit']} tokens used, {o['tokens']['used'] - o['tokens']['limit']} more than allowed"] if "tokens" in o else []
    parts += [f"{usd(micro(o['usd']['used']))} of {usd(micro(o['usd']['limit']))} used, {usd(micro(o['usd']['used']) - micro(o['usd']['limit']))} more than allowed"] if "usd" in o else []
    return "OVER BUDGET: " + "; ".join(parts) if parts else None


def line(ex):
    s, limit_ = summary(ex), cap(ex)
    of = f" of {usd(limit_)}" if limit_ is not None else ""
    if not any(s["runs"].values()) and s["complete"]:
        return "none, no worker run yet" + (f" (limit {usd(limit_)})" if limit_ is not None else "")
    if s["usd"] is None:
        text = "not known (no token count, or no price for the model)" + (f"; limit {usd(limit_)}" if limit_ is not None else "")
    else:
        text = ("" if s["complete"] else "at least ") + usd(micro(s["usd"])) + of + (f" ({WHO.get(s['billing'], WHO['unknown'])})" if s["usd"] else "")
    extra = used(ex) - micro(s["usd"] or 0)
    return text + (f"; {usd(extra)} more is treated as used, because the cost of a call or run is unknown" if limit_ is not None and extra > 0 else "")
