"""taskrail audit: local, deterministic context-efficiency audit of Claude Code and Codex transcripts.

No network, no credentials, no model calls. Transcripts are opened read-only and streamed line by line.
Reports contain numbers, whitelisted tool/model names and salted-free short hashes only: never prompts,
tool inputs/outputs, paths, source code, or working directories.

Pipeline: parse_file() -> FileData (numeric, cacheable)  ->  analyze() (pure) -> render_md()/JSON.
Method and limits: docs/research/AUDIT_METHOD.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import boundary, redact

SCHEMA = 4
TTL_S = 300            # default cache TTL when the log does not say; Claude usage records carry the real split (see _ttl_of)
TTL_LONG_S = 3600
COMPACT_DROP = 0.6     # context falling below 60% of the previous call (prev > 20k) = compaction/reset
RESULT_CAP_TOK = 2000  # modeled scenario: tool results bounded to this many tokens
BIG_RESULT_TOK = 8000  # "oversized" tool-result threshold (estimated tokens)
CHARS_PER_TOK = 4      # tokens are estimated from result length; labelled ESTIMATE everywhere

# per 1M tokens. Claude rows: list prices cached in the claude-api skill (2026-11); the Haiku cache rows and all
# cache_write rows (1.25x input) are ASSUMPTIONS. Override with --prices. Unknown models are never guessed.
DEFAULT_PRICES = {
    "claude-opus-5-5": {"in": 4.0, "out": 20.0, "cache_read": 0.20, "cache_write": 5.0},
    "claude-sonnet-5-5": {"in": 2.0, "out": 10.0, "cache_read": 0.10, "cache_write": 2.5},
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125},
    # older / larger models: in/out are list prices; cache_read (10% of input) and cache_write (125%) are ASSUMED
    "claude-haiku-4-5": {"in": 1.0, "out": 5.0, "cache_read": 0.10, "cache_write": 1.25},
    "claude-opus-4-8": {"in": 5.0, "out": 25.0, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-7": {"in": 5.0, "out": 25.0, "cache_read": 0.50, "cache_write": 6.25},
    "claude-opus-4-6": {"in": 5.0, "out": 25.0, "cache_read": 0.50, "cache_write": 6.25},
    "claude-fable-5-2": {"in": 8.0, "out": 40.0, "cache_read": 0.20, "cache_write": 10.0},
    "claude-mythos-5-2": {"in": 8.0, "out": 40.0, "cache_read": 0.20, "cache_write": 10.0},
}
ASSUMED_CACHE_PRICE_MODELS = {"claude-haiku-5-5", "claude-haiku-4-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6", "claude-fable-5-2", "claude-mythos-5-2", "claude-sonnet-5-5", "claude-opus-5-5"}
def _disp(name: str) -> str:
    """Display name for a tool: MCP tool names can identify connected services, so they collapse to one label."""
    return "mcp_tool" if name.startswith("mcp__") else name


SAFE_NAME = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
MAX_LINE_BYTES = 8 * 1024 * 1024   # a single transcript record larger than this is skipped, not parsed
MAX_TOKENS_FIELD = 10**10          # a per-call token count above this is treated as corrupt (0), never trusted
MAX_ROW_USD = 10**9                # a spend row above this is treated as malformed
# totals for one audit, far above real histories; a run that reaches one stops reading and says so in the report. Change with --limit.
LIMITS = {"files": 200_000, "bytes": 1 << 40, "records": 500_000_000, "calls": 20_000_000}  # calls: retained model and tool calls


class Budget:
    """What one audit has read and what it had to leave out."""

    def __init__(self, limits=None):
        self.limits, self.used, self.hit = {**LIMITS, **(limits or {})}, Counter(), []
        self.links = self.unreadable = self.oversized = 0

    def take(self, what: str, n: int = 1) -> bool:
        if self.used[what] + n > self.limits[what]:
            if what not in self.hit:
                self.hit.append(what)
            return False
        self.used[what] += n
        return True

    def full(self) -> bool:
        """Stop reading. The files limit only ends the search: the files found before it are still read."""
        return any(k != "files" for k in self.hit)

    def report(self) -> dict:
        return {"partial": bool(self.hit or self.unreadable), "limits_reached": {k: self.limits[k] for k in self.hit}, "links_skipped": self.links,
                "unreadable_skipped": self.unreadable, "oversized_records_skipped": self.oversized}


def _int(v):
    """Tolerant token-count conversion: any unexpected shape or magnitude becomes 0 instead of aborting the whole audit."""
    try:
        n = int(v or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    return n if 0 <= n <= MAX_TOKENS_FIELD else 0


def _model(v):
    """Model names come from logs, which are untrusted: keep only short identifier-like strings, else 'other'."""
    return v if isinstance(v, str) and SAFE_NAME.match(v) else "other"

RE_SLEEP = re.compile(r"\b(sleep|Start-Sleep|timeout /t|wait)\b", re.I)
RE_COMMIT = re.compile(r"\bgit\s+(-\S+\s+)*commit\b")
RE_TEST = re.compile(r"\b(pytest|unittest|npm\s+(run\s+)?test|cargo\s+test|go\s+test|jest|vitest)\b")
FLAG_SLEEP, FLAG_EDIT, FLAG_COMMIT, FLAG_TEST = 1, 2, 4, 8
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"}


# ------------------------------------------------------------------ helpers
def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf8", "replace")).hexdigest()[:12]


def _key(s: str) -> str:
    """An id from a log as a dictionary key: a very long one is kept as its hash."""
    return s if len(s) <= 256 else "long:" + _h(s)


def _is_link(st) -> bool:
    """A symbolic link, a Windows junction or another name surrogate (lstat result). Cloud-storage placeholders are not links."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0) & 0x20000000)


class NotRegular(OSError):
    """The path is a link, goes through one, or is not a regular file. It was not read."""


def _open_regular(path):
    """Open for reading without following a link. `path` lies below a folder whose own links are already resolved."""
    st = os.lstat(path)
    if _is_link(st) or not stat.S_ISREG(st.st_mode):
        raise NotRegular("not a regular file")
    f = os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)), "rb")
    try:  # what was opened, and that no folder on the way became a link meanwhile
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or os.path.normcase(os.path.realpath(path)) != os.path.normcase(path)
                or (os.name != "nt" and not os.path.samestat(st, os.lstat(path)))):
            raise NotRegular("not a regular file")
    except BaseException:
        f.close()
        raise
    return f


def _lines(f, budget):
    """The records of an open file, each at most MAX_LINE_BYTES; a longer one is dropped in small pieces, never held in memory."""
    while not budget.full():
        raw = f.readline(MAX_LINE_BYTES + 1)
        if not raw or not budget.take("bytes", len(raw)) or not budget.take("records"):
            return
        if len(raw) <= MAX_LINE_BYTES:
            yield raw
            continue
        budget.oversized += 1
        while raw and not raw.endswith(b"\n"):
            raw = f.readline(1 << 16)
            if not budget.take("bytes", len(raw)):
                return


def _ts(v) -> float:
    if not isinstance(v, str) or len(v) < 19:
        return 0.0
    try:
        import datetime as dt
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        return t if 0 < t < 4102444800 else 0.0  # before 1970 or after 2099: no real record, and some systems cannot turn it back into a date
    except Exception:
        return 0.0


def _text_len(o) -> int:
    if isinstance(o, str):
        return len(o)
    if isinstance(o, list):
        return sum(_text_len(x) for x in o)
    if isinstance(o, dict):
        return _text_len(o.get("text") or o.get("content") or "")
    return 0


def _flags(name: str, cmdtext: str) -> int:
    f = 0
    if name in EDIT_TOOLS:
        f |= FLAG_EDIT
    if cmdtext:
        if RE_SLEEP.search(cmdtext):
            f |= FLAG_SLEEP
        if RE_COMMIT.search(cmdtext):
            f |= FLAG_COMMIT
        if RE_TEST.search(cmdtext):
            f |= FLAG_TEST
        if "apply_patch" in cmdtext:
            f |= FLAG_EDIT
    return f


def _norm_input(inp) -> tuple[str, str]:
    """-> (stable hash of the call's semantic input, transient command text for flag detection only)."""
    if isinstance(inp, dict):
        d = {k: v for k, v in inp.items() if k not in ("description", "timeout", "run_in_background")}
        cmd = d.get("command") or d.get("cmd") or ""
        return _h(json.dumps(d, sort_keys=True, default=str)), cmd if isinstance(cmd, str) else json.dumps(cmd)
    s = inp if isinstance(inp, str) else json.dumps(inp, default=str)
    return _h(s), s


SHAPE_VERBS = {"git", "python", "python3", "py", "pytest", "pip", "npm", "npx", "node", "cargo", "go", "make", "ls", "cat", "grep", "rg",
               "find", "sed", "awk", "head", "tail", "wc", "echo", "mkdir", "cp", "mv", "rm", "touch", "diff", "curl", "bash", "sh",
               "powershell", "pwsh", "tree", "dir", "type", "test", "chmod", "pwd", "which", "sort", "uniq", "cut", "jq", "docker",
               "ssh", "tar", "unzip", "tsc", "ruff", "black", "mypy", "uv", "gh", "sleep", "tee", "xargs", "stat", "date", "ps", "kill"}
SHAPE_SUB = {"git": {"status", "diff", "log", "add", "commit", "push", "pull", "checkout", "branch", "show", "stash", "fetch", "merge",
                     "rebase", "clone", "init", "remote", "restore", "reset", "tag"}, "npm": {"install", "test", "run", "ci", "build", "start"},
             "cargo": {"build", "test", "run", "check", "fmt", "clippy"}, "go": {"build", "test", "run", "vet", "mod"},
             "pip": {"install", "list", "show", "freeze"}, "docker": {"ps", "build", "run", "logs", "compose"}, "gh": {"pr", "run", "issue", "api"}}
PY_MODULES = {"unittest", "pytest", "pip", "venv", "compileall", "json.tool", "http.server"}
_SEG = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")


def _shape(cmd: str) -> str:
    """Coarse, allowlisted command shape such as 'git status' or 'python -m unittest'. Anything outside the vocabulary is 'other';
    paths, arguments and program names never appear. '+' marks a compound command."""
    segs = [x for x in _SEG.split(cmd.strip()) if x.strip()]
    segs = [x for x in segs if not re.match(r"\s*(cd|export|set|source|\.)\b", x) and not re.match(r"\s*[A-Za-z_]+=\S*\s*$", x)] or segs[:1]
    if not segs:
        return "other"
    toks = re.sub(r"^(\s*[A-Za-z_][A-Za-z0-9_]*=\S*\s+)+", "", segs[0]).split()
    if not toks:
        return "other"
    verb = re.sub(r"\.exe$", "", toks[0].replace("\\", "/").rsplit("/", 1)[-1].lower())
    if verb not in SHAPE_VERBS:
        out = "other"
    else:
        out = verb
        t2 = toks[1] if len(toks) > 1 else ""
        if verb in SHAPE_SUB and t2 in SHAPE_SUB[verb]:
            out += " " + t2
        elif verb in ("python", "python3", "py"):
            if t2 == "-m" and len(toks) > 2 and toks[2] in PY_MODULES:
                out += " -m " + toks[2]
            elif t2 == "-c":
                out += " -c"
            elif t2.endswith(".py"):
                out += " script"
    return out + ("+" if len(segs) > 1 else "")


# ------------------------------------------------------------------ parsing (streaming)
class FileData(dict):
    """source, role, session, calls[], tools[], span/active/idle seconds, tags[], bytes."""


def parse_file(f, source: str, role: str, session: str, tags: dict[str, list[bytes]], budget: Budget) -> FileData:
    """f: the open transcript."""
    fd = FileData(source=source, role=role, session=session, calls=[], tools=[], span=0.0, active=0.0, idle=0.0,
                  tags=[], bytes=0, dup_records=0, no_usage=0, schema=SCHEMA)
    found = set()
    size, records, oversized = budget.used["bytes"], budget.used["records"], budget.oversized
    parse = _parse_claude if source == "claude" else _parse_codex
    parse(f, fd, tags, found, budget)
    fd["bytes"], fd["records"], fd["oversized"] = budget.used["bytes"] - size, budget.used["records"] - records, budget.oversized - oversized
    fd["tags"] = sorted(found)
    return fd


def _tick(fd, state, t):
    if not t:
        return
    last = state.get("last")
    if last:
        gap = t - last
        if 0 < gap <= TTL_S:
            fd["active"] += gap
        elif gap > TTL_S:
            fd["idle"] += gap
    state["last"] = t
    state.setdefault("first", t)
    fd["span"] = t - state["first"]


def _parse_claude(f, fd, tags, found, budget):
    calls: dict[str, list] = {}      # key -> call row
    order: list[str] = []
    uses: dict[str, dict] = {}       # tool_use_id -> tool row
    st: dict = {}
    prev_nonassistant = 0.0
    for raw in _lines(f, budget):
        for name, needles in tags.items():
            if name not in found and any(nd in raw for nd in needles):
                found.add(name)
        if b'"assistant"' not in raw and b'"user"' not in raw:
            continue
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if not isinstance(d, dict):
            fd["bad_records"] = fd.get("bad_records", 0) + 1
            continue
        typ, m = d.get("type"), d.get("message")
        if typ not in ("assistant", "user") or not isinstance(m, dict):
            continue
        t = _ts(d.get("timestamp"))
        _tick(fd, st, t)
        if typ == "user":
            prev_nonassistant = t or prev_nonassistant
            c = m.get("content")
            if isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        tid = b.get("tool_use_id")
                        row = uses.get(_key(tid)) if isinstance(tid, str) else None
                        if row is not None and row["rh"] == "":
                            body = b.get("content")
                            row["rchars"] = _text_len(body)
                            row["rh"] = _h(json.dumps(body, sort_keys=True, default=str)[:200000])
                            row["wait"] = max(0.0, t - row["t"]) if t and row["t"] else 0.0
                            row["err"] = bool(b.get("is_error"))
            continue
        u = m.get("usage")
        if not isinstance(u, dict):
            fd["no_usage"] += 1
            continue
        key = _key(f"{m.get('id')}|{d.get('requestId')}")
        fresh = _int(u.get("input_tokens"))
        wr = _int(u.get("cache_creation_input_tokens"))
        rd = _int(u.get("cache_read_input_tokens"))
        out = _int(u.get("output_tokens"))
        w1 = _int((u.get("cache_creation") if isinstance(u.get("cache_creation"), dict) else {}).get("ephemeral_1h_input_tokens"))
        if key in calls:
            r = calls[key]
            fd["dup_records"] += 1
            r["fresh"], r["write"], r["read"], r["out"] = max(r["fresh"], fresh), max(r["write"], wr), max(r["read"], rd), max(r["out"], out)
            r["w1"] = max(r["w1"], w1)
            idx = r["i"]
        else:
            if not budget.take("calls"):
                break
            idx = len(order)
            order.append(key)
            lat = (t - prev_nonassistant) if (t and prev_nonassistant and 0 <= t - prev_nonassistant <= 1800) else -1.0
            calls[key] = dict(i=idx, k=_h(key), t=t, model=_model(m.get("model")), fresh=fresh, write=wr, read=rd, out=out, lat=lat, w1=w1, tu=0, tx=0)
        c = m.get("content")
        if isinstance(c, list):
            for b in c:
                if isinstance(b, dict) and b.get("type") == "text":
                    calls[key]["tx"] += _text_len(b.get("text"))      # length only; text is never stored
                if isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("id"), str) and _key(b["id"]) not in uses:
                    if not budget.take("calls"):
                        break
                    calls[key]["tu"] += 1
                    name = b.get("name")
                    name = name if isinstance(name, str) and name else "?"  # a non-string tool name must not abort the audit
                    ih, cmd = _norm_input(b.get("input"))
                    uses[_key(b["id"])] = dict(ci=idx, name=name if SAFE_NAME.match(name) else "other", ih=ih, rh="", rchars=0,
                                         t=t, wait=0.0, fl=_flags(name, cmd), err=False,
                                         sh=_shape(cmd) if name in ("Bash", "PowerShell") else "")
    fd["calls"] = [calls[k] for k in order]
    fd["tools"] = list(uses.values())


def _parse_codex(f, fd, tags, found, budget):
    rec_calls, cnt_calls = {}, {}    # token_usage_record rows / token_count rows (use one source per file)
    rec_order, cnt_order = [], []
    uses: dict[str, dict] = {}
    st: dict = {}
    model = "?"
    prev_nonassistant = 0.0
    for raw in _lines(f, budget):
        for name, needles in tags.items():
            if name not in found and any(nd in raw for nd in needles):
                found.add(name)
        if (b"token_usage_record" not in raw and b"token_count" not in raw and b"_call" not in raw
                and b"turn_context" not in raw and b'"session_meta"' not in raw):
            continue
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if not isinstance(d, dict):
            fd["bad_records"] = fd.get("bad_records", 0) + 1
            continue
        typ, p = d.get("type"), d.get("payload") if isinstance(d.get("payload"), dict) else {}
        t = _ts(d.get("timestamp"))
        _tick(fd, st, t)
        if typ == "turn_context":
            model = _model(p.get("model")) if p.get("model") else model
        elif typ == "token_usage_record":
            u = p.get("usage") if isinstance(p.get("usage"), dict) else {}
            key = _key(str(p.get("response_id") or f"{p.get('turn_id')}|{u.get('total_tokens')}|{len(rec_order)}"))
            if key in rec_calls:
                fd["dup_records"] += 1
                continue
            if not budget.take("calls"):
                break
            rec_calls[key] = _codex_row(len(rec_order), key, t, model, u, prev_nonassistant)
            rec_order.append(key)
        elif typ == "event_msg" and p.get("type") == "token_count" and isinstance(p.get("info"), dict):
            info = p["info"]
            u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else {}
            tot = info.get("total_token_usage") if isinstance(info.get("total_token_usage"), dict) else {}
            key = _key(f"{tot.get('total_tokens')}|{tot.get('input_tokens')}|{tot.get('output_tokens')}")
            if key in cnt_calls:
                fd["dup_records"] += 1
                continue
            if not budget.take("calls"):
                break
            cnt_calls[key] = _codex_row(len(cnt_order), key, t, model, u, prev_nonassistant)
            cnt_order.append(key)
        elif typ == "response_item":
            pt = p.get("type")
            if pt in ("function_call", "custom_tool_call"):
                cid = p.get("call_id")
                name = p.get("name")
                name = name if isinstance(name, str) and name else "?"  # a non-string tool name must not abort the audit
                ih, cmd = _norm_input(p.get("arguments") if pt == "function_call" else p.get("input"))
                if isinstance(cid, str) and cid and _key(cid) not in uses:
                    if not budget.take("calls"):
                        break
                    uses[_key(cid)] = dict(ci=-1, name=name if SAFE_NAME.match(name) else "other", ih=ih, rh="", rchars=0,
                                     t=t, wait=0.0, fl=_flags(name, cmd), seq=len(rec_order) if rec_calls or not cnt_calls else len(cnt_order))
            elif pt in ("function_call_output", "custom_tool_call_output"):
                cid_out = p.get("call_id")
                row = uses.get(_key(cid_out)) if isinstance(cid_out, str) else None
                prev_nonassistant = t or prev_nonassistant
                if row is not None and row["rh"] == "":
                    body = p.get("output")
                    row["rchars"] = _text_len(body)
                    row["rh"] = _h(json.dumps(body, sort_keys=True, default=str)[:200000])
                    row["wait"] = max(0.0, t - row["t"]) if t and row["t"] else 0.0
    rows, order = (rec_calls, rec_order) if rec_calls else (cnt_calls, cnt_order)
    fd["calls"] = [rows[k] for k in order]
    n = len(fd["calls"])
    for r in uses.values():                       # attach to the call that issued it (the next usage record)
        r["ci"] = min(r.pop("seq", 0), max(n - 1, 0))
    fd["tools"] = list(uses.values())


def _codex_row(idx, key, t, model, u, prev):
    inp = _int(u.get("input_tokens"))
    cached = _int(u.get("cached_input_tokens"))
    wr = _int(u.get("cache_write_input_tokens"))
    return dict(i=idx, k=_h(key), t=t, model=model, fresh=max(0, inp - cached - wr), write=wr, read=cached,
                out=_int(u.get("output_tokens")), lat=(t - prev) if prev and 0 <= t - prev <= 1800 else -1.0, w1=0)


# ------------------------------------------------------------------ pricing
def load_prices(path: str | None) -> dict:
    prices = {k: dict(v) for k, v in DEFAULT_PRICES.items()}
    if path:
        with open(path, encoding="utf8") as pf:
            raw = json.load(pf)
        raw = raw.get("usd_per_1m", raw)
        for k, v in raw.items():
            if not isinstance(v, dict):
                continue
            prices[k] = {"in": v.get("in", 0), "out": v.get("out", 0),
                         "cache_read": v.get("cache_read", v.get("cached", v.get("in", 0))),
                         "cache_write": v.get("cache_write", v.get("in", 0)),
                         **({"cache_write_1h": v["cache_write_1h"]} if "cache_write_1h" in v else {})}
    return prices


def price_for(prices: dict, model: str):
    best = None
    for k in prices:
        if model.startswith(k) and (best is None or len(k) > len(best)):
            best = k
    return prices[best] if best else None


def write_usd(p, c) -> float:
    """Cost of a call's cache writes: the one-hour part (Claude logs report it) at 2x input unless the table says otherwise."""
    w1 = min(c.get("w1", 0), c["write"])
    return ((c["write"] - w1) * p["cache_write"] + w1 * p.get("cache_write_1h", 2 * p["in"])) / 1e6


def call_usd(p, c) -> float:
    return write_usd(p, c) + (c["fresh"] * p["in"] + c["read"] * p["cache_read"] + c["out"] * p["out"]) / 1e6


# ------------------------------------------------------------------ analysis (pure)
def _ttl_of(calls) -> int:
    """Cache TTL in force for a file: 1 hour if most cache-write tokens were 1-hour writes (Claude usage records
    split them), else the 5-minute default. Logs without the split (e.g. Codex) fall back to the default: a limit."""
    w, w1 = sum(c["write"] for c in calls), sum(c.get("w1", 0) for c in calls)
    return TTL_LONG_S if w and w1 >= 0.5 * w else TTL_S


def _motifs(rows):
    """Recurring structure among narrow-case requests, from allowlisted shapes and command hashes only. rows = (session, prev_shape,
    shape, pair_hash, usd). Out-of-sample: successor table fit on sessions with an even hash, scored on odd ones."""
    n = len(rows)
    if not n:
        return {"candidates": 0}
    bi = Counter((a, b) for _, a, b, _, _ in rows)
    sess_of: dict[str, set] = defaultdict(set)
    for ss, _, _, ph, _ in rows:
        sess_of[ph].add(ss)
    rec = [r for r in rows if len(sess_of[r[3]]) >= 2]
    fit = lambda grp: {a: Counter(b for _, x, b, _, _ in grp if x == a).most_common(1)[0][0] for a in {x for _, x, _, _, _ in grp}}
    tr = [r for r in rows if int(_h(r[0]), 16) % 2 == 0]
    te = [r for r in rows if int(_h(r[0]), 16) % 2 == 1]
    table = fit(tr) if tr else {}
    hit = [r for r in te if table.get(r[1]) == r[2]]
    return {"candidates": n, "usd": round(sum(r[4] for r in rows), 2),
            "top_shape_bigrams": [{"from": a, "to": b, "count": k} for (a, b), k in bi.most_common(10)],
            "literal_pair_recurs_in_2plus_sessions": {"requests": len(rec), "share": round(len(rec) / n, 4), "usd": round(sum(r[4] for r in rec), 2)},
            "shape_predictable_out_of_sample": {"tested": len(te), "hits": len(hit), "share": round(len(hit) / max(1, len(te)), 4),
                                                "usd": round(sum(r[4] for r in hit), 2),
                                                "note": "same command shape as the most common successor in other sessions; weaker than a literal match"}}


def analyze(files: list[FileData], prices: dict) -> dict:
    """Globally dedupe calls and tool events, then derive every metric from the deduped arrays."""
    seen_calls: set = set()
    dups_global = 0
    sessions: dict[str, list[FileData]] = defaultdict(list)
    for fd in files:
        keep = []
        for c in fd["calls"]:
            if c["model"] == "<synthetic>" and not (c["fresh"] + c["write"] + c["read"] + c["out"]):
                continue
            kk = (fd["source"], c["k"])
            if kk in seen_calls:
                dups_global += 1
                continue
            seen_calls.add(kk)
            keep.append(c)
        fd["_calls"] = keep
        sessions[f"{fd['source']}:{fd['session']}"].append(fd)

    # Decision-reuse headroom (CEILING). A model request is a candidate when it emitted only tool calls (no text)
    # right after a request whose tool results all came back clean. Whether the action was knowable one step earlier
    # cannot be seen in a log, so this bounds what guarded decision reuse could ever address; it is not a saving.
    reuse = Counter()
    motif_rows: list = []
    for fd in files:
        if fd["source"] != "claude":
            continue
        by_i = {c["i"]: c for c in fd["_calls"]}
        tl_by_ci: dict[int, list] = defaultdict(list)
        for t in fd["tools"]:
            tl_by_ci[t["ci"]].append(t)
        run = 0
        for c in fd["_calls"]:
            ts = tl_by_ci.get(c["i"], [])
            if not c.get("tu"):
                run = 0
                continue
            reuse["tool_requests"] += 1
            prev = by_i.get(c["i"] - 1)
            pts = tl_by_ci.get(prev["i"], []) if prev else []
            clean = bool(pts) and all(x["rh"] and not x.get("err") for x in pts)
            cand = clean and not c.get("tx")
            if not cand:
                run = 0
                continue
            shell = all(x["name"] in ("Bash", "PowerShell") for x in pts + ts) if ts else False
            p = price_for(prices, c["model"])
            tok = c["fresh"] + c["write"] + c["read"] + c["out"]
            if shell and pts and ts:
                motif_rows.append((fd["session"], pts[-1]["sh"], ts[0]["sh"], pts[-1]["ih"] + ts[0]["ih"], call_usd(p, c) if p else 0.0))
            for tag in (("tool_only_after_clean_result",) + (("shell_chain_after_clean_exit",) if shell else ())):
                reuse[tag + ".requests"] += 1
                reuse[tag + ".tokens"] += tok
                if p:
                    reuse[tag + ".usd"] += call_usd(p, c)
                else:
                    reuse[tag + ".unpriced"] += 1
            run += 1
            if run == 2:
                reuse["chains_of_2plus"] += 1
            if run >= 2:
                reuse["requests_in_chains"] += 1

    motifs = _motifs(motif_rows)
    T = Counter()
    by_model: dict[str, Counter] = defaultdict(Counter)
    unpriced = Counter()
    ctx_first_main, ctx_first_sub, growth, lat_model, lat_tool = [], [], [], [], []
    compactions = 0
    cache = Counter()
    opp = defaultdict(lambda: Counter())
    tools_by_name: Counter = Counter()
    redundant_by_name: Counter = Counter()
    sub = dict(files=0, calls=0, tokens=0, usd=0.0, fixed_overhead_tokens=0, small=0, small_tokens=0, cross_dup=0, cross_dup_tok=0)
    work = Counter()
    fixed_read_tokens = 0
    sess_tot: dict = {}
    prefix_read_price_sum = 0.0
    prefix_usd = 0.0
    ttl_mix: Counter = Counter()
    kind_usd: Counter = Counter()
    role_model: dict = defaultdict(Counter)
    big = []                                       # (carried_cost_tokens_proxy, name, est_tokens)
    active = idle = span = 0.0
    usd_total = 0.0

    for sid, fds in sessions.items():
        events = []                                # (ts, fd_index, tool)
        for fi, fd in enumerate(fds):
            calls = fd["_calls"]
            active += fd["active"]
            idle += fd["idle"]
            span += fd["span"]
            n = len(calls)
            if not n:
                continue
            ctx = [c["fresh"] + c["write"] + c["read"] for c in calls]
            comp_idx = [i for i in range(1, n) if ctx[i - 1] > 20000 and ctx[i] < COMPACT_DROP * ctx[i - 1]]
            compactions += len(comp_idx)
            seg_end = {}
            ends = comp_idx + [n]
            s = 0
            for e in ends:
                for i in range(s, e):
                    seg_end[i] = e
                s = e
            ttl = _ttl_of(calls)
            ttl_mix[ttl] += sum(c["write"] for c in calls)
            (ctx_first_sub if fd["role"] == "subagent" else ctx_first_main).append(ctx[0])
            baseline = min(ctx[:3])
            fixed_read_tokens += baseline * (n - 1)
            p0 = price_for(prices, calls[0]["model"])
            if p0:
                prefix_usd += baseline * (n - 1) * p0["cache_read"] / 1e6
            if fd["role"] == "subagent":
                sub["files"] += 1
                sub["calls"] += n
                sub["fixed_overhead_tokens"] += ctx[0]
                if n <= 3 and sum(ctx) > 100000:
                    sub["small"] += 1
                    sub["small_tokens"] += sum(ctx)
            st_ = sess_tot.setdefault(sid, Counter())
            for i, c in enumerate(calls):
                p = price_for(prices, c["model"])
                st_["tokens"] += c["fresh"] + c["write"] + c["read"] + c["out"]
                st_["calls"] += 1
                rm = role_model[f"{fd['role']}|{c['model']}"]
                rm["calls"] += 1
                rm["tokens"] += c["fresh"] + c["write"] + c["read"] + c["out"]
                rm["usd_x10000"] += int(call_usd(p, c) * 10000) if p else 0
                if fd["role"] == "subagent":
                    sub["tokens"] += c["fresh"] + c["write"] + c["read"] + c["out"]
                    sub["usd"] += call_usd(p, c) if p else 0.0
                if p:
                    st_["usd_x100"] += int(call_usd(p, c) * 100)
                    prefix_read_price_sum += p["cache_read"]
                for k in ("fresh", "write", "read", "out"):
                    T[k] += c[k]
                    by_model[c["model"]][k] += c[k]
                T["calls"] += 1
                by_model[c["model"]]["calls"] += 1
                if p:
                    u = call_usd(p, c)
                    usd_total += u
                    kind_usd["fresh_input"] += c["fresh"] * p["in"] / 1e6
                    kind_usd["cache_write"] += write_usd(p, c)
                    kind_usd["cache_read"] += c["read"] * p["cache_read"] / 1e6
                    kind_usd["output"] += c["out"] * p["out"] / 1e6
                    by_model[c["model"]]["usd"] += u
                else:
                    unpriced[c["model"]] += c["fresh"] + c["write"] + c["read"] + c["out"]
                if i:
                    if ctx[i] > ctx[i - 1]:
                        growth.append(ctx[i] - ctx[i - 1])
                    gap = c["t"] - calls[i - 1]["t"] if c["t"] and calls[i - 1]["t"] else 0
                    prev = ctx[i - 1]
                    missed = c["fresh"] + c["write"]
                    if prev > 5000 and c["read"] < 0.5 * prev and missed > 0.5 * prev and i not in comp_idx:
                        rec = min(missed, prev)
                        cause = "ttl_gap" if gap > ttl else "early_invalidation"
                        cache[cause + "_events"] += 1
                        cache[cause + "_tokens"] += rec
                        if c["write"]:
                            cache["rebuild_write_tokens"] += min(c["write"], rec)
                        oname = "early_cache_invalidation" if cause == "early_invalidation" else "ttl_gap_rebuild"
                        opp[oname]["events"] += 1
                        opp[oname]["tokens"] += rec
                        if p:
                            price_miss = p["cache_write"] if c["write"] else p["in"]
                            opp[oname]["usd"] += rec * (price_miss - p["cache_read"]) / 1e6
                        else:
                            opp[oname]["unpriced_events"] += 1
                    elif i in comp_idx:
                        cache["compaction_events"] += 1
                if c["lat"] >= 0:
                    lat_model.append(c["lat"])
            per_call_tools = Counter(t["ci"] for t in fd["tools"])
            for t in fd["tools"]:
                tools_by_name[_disp(t["name"])] += 1
                work["edit_calls"] += bool(t["fl"] & FLAG_EDIT)
                work["commits"] += bool(t["fl"] & FLAG_COMMIT)
                work["test_runs"] += bool(t["fl"] & FLAG_TEST)
                if t["wait"]:
                    lat_tool.append(t["wait"])
                events.append((t["t"], fi, t, calls, ctx, seg_end, per_call_tools))
        # tool redundancy and result carry-forward, session-wide (parent + subagents), time ordered
        last_rh: dict[tuple, tuple] = {}
        for ts, fi, t, calls, ctx, seg_end, ptc in sorted(events, key=lambda e: e[0]):
            n = len(calls)
            ci = min(t["ci"], n - 1)
            if ci < 0:
                continue
            c = calls[ci]
            p = price_for(prices, c["model"])
            tok = t["rchars"] // CHARS_PER_TOK
            reads = max(0, seg_end.get(ci, n) - (ci + 1))
            carry = (lambda x: x * (p["cache_write"] + max(0, reads - 1) * p["cache_read"]) / 1e6) if p else (lambda x: 0.0)
            key = (t["name"], t["ih"])
            who = fds[fi].get("path_id", id(fds[fi]))
            if tok >= BIG_RESULT_TOK:
                big.append((tok * max(reads, 1), _disp(t["name"]), tok))
                o = opp["oversized_results_capped_2k"]
                o["events"] += 1
                o["tokens"] += (tok - RESULT_CAP_TOK) * max(reads, 1)
                if p:
                    o["usd"] += carry(tok - RESULT_CAP_TOK)
                else:
                    o["unpriced_events"] += 1
            prior = last_rh.get(key)
            # a repeat is redundant only if the earlier identical result is still in this agent's live context
            # (same file and no compaction since), or was produced by a different agent (context not shared)
            if t["rh"] and prior and prior[0] == t["rh"] and (prior[1] != who or prior[2] == seg_end.get(ci, n)):
                o = opp["redundant_unchanged_calls"]
                o["events"] += 1
                o["tokens"] += tok * max(reads, 1) + ctx[ci] // max(ptc.get(ci, 1), 1)
                if p:
                    o["usd"] += carry(tok) + call_usd(p, c) / max(ptc.get(ci, 1), 1)
                else:
                    o["unpriced_events"] += 1
                redundant_by_name[_disp(t["name"])] += 1
                if t["fl"] & FLAG_SLEEP:
                    o["polling_events"] += 1
                if prior[1] != who:
                    sub["cross_dup"] += 1
                    sub["cross_dup_tok"] += tok
            if t["rh"]:
                last_rh[key] = (t["rh"], who, seg_end.get(ci, n))

    top_sessions = [{"session": _h(k), "source": k.split(":", 1)[0], "calls": v["calls"], "tokens": v["tokens"],
                     "api_equivalent_usd": round(v["usd_x100"] / 100, 2)} for k, v in sorted(sess_tot.items(), key=lambda kv: -kv[1]["tokens"])[:10]]
    ctxm = sorted(ctx_first_main)
    med = lambda a: a[len(a) // 2] if a else 0
    pct = lambda a, q: sorted(a)[min(len(a) - 1, int(len(a) * q))] if a else 0
    total_in = T["fresh"] + T["write"] + T["read"]
    ranked = sorted(((k, dict(v)) for k, v in opp.items() if k != "ttl_gap_rebuild"), key=lambda kv: (-kv[1].get("usd", 0), -kv[1].get("tokens", 0)))
    return {
        "scope": {"files": len(files), "sessions": len(sessions), "calls_after_dedup": T["calls"],
                  "duplicate_records_within_files": sum(f["dup_records"] for f in files),
                  "duplicate_calls_across_files": dups_global, "records_without_usage": sum(f["no_usage"] for f in files),
                  "bytes_read": sum(f["bytes"] for f in files)},
        "tokens": {"fresh_input": T["fresh"], "cache_write": T["write"], "cache_read": T["read"], "output": T["out"],
                   "total_processed": total_in + T["out"], "cache_read_share_of_input": round(T["read"] / total_in, 4) if total_in else 0},
        "by_role_model": [{"role": k.split("|")[0], "model": k.split("|", 1)[1], "calls": v["calls"], "tokens": v["tokens"],
                           "api_equivalent_usd": round(v["usd_x10000"] / 10000, 2)}
                          for k, v in sorted(role_model.items(), key=lambda kv: (-kv[1]["usd_x10000"], -kv[1]["tokens"]))[:12]],
        "by_model": {m: dict(v, usd=round(v["usd"], 4)) for m, v in by_model.items()},
        "api_equivalent_usd": round(usd_total, 2),
        "api_equivalent_usd_by_token_type": {k: round(v, 2) for k, v in kind_usd.items()},
        "unpriced_tokens_by_model": {k: v for k, v in unpriced.items() if v},
        "priced_share_of_tokens": round(1 - sum(unpriced.values()) / max(1, T["fresh"] + T["write"] + T["read"] + T["out"]), 4),
        "context": {"first_call_context_median_main": med(ctxm), "first_call_context_median_subagent": med(sorted(ctx_first_sub)),
                    "growth_per_call_median": med(sorted(growth)), "growth_per_call_p90": pct(growth, 0.9),
                    "compactions_or_resets": compactions,
                    "fixed_prefix_read_tokens": fixed_read_tokens, "fixed_prefix_read_usd_priced": round(prefix_usd, 2),
                    "fixed_prefix_share_of_cache_read": round(fixed_read_tokens / T["read"], 4) if T["read"] else 0},
        "cache": dict(cache, rebuild_share_of_cache_writes=round(cache["rebuild_write_tokens"] / T["write"], 4) if T["write"] else 0, write_tokens_under_1h_ttl_files=ttl_mix[TTL_LONG_S], write_tokens_under_5m_default_files=ttl_mix[TTL_S]),
        "top_sessions": top_sessions,
        "sessions_over_100M_tokens": sum(1 for v in sess_tot.values() if v["tokens"] >= 100_000_000),
        "prefix_sensitivity_usd_per_10k_tokens": round(10000 * prefix_read_price_sum / 1e6, 2),
        "tools": {"calls": sum(tools_by_name.values()), "top": tools_by_name.most_common(8),
                  "redundant_unchanged_top": redundant_by_name.most_common(5),
                  "oversized_results": len(big), "oversized_top_names": Counter(n for _, n, _ in big).most_common(5)},
        "decision_reuse_headroom": {
            "scope": "Claude transcripts only (Codex logs do not retain per-request text). CEILING, overlaps every other opportunity; not additive, not a saving.",
            "tool_requests": reuse["tool_requests"],
            **{k: {"requests": reuse[k + ".requests"], "tokens": reuse[k + ".tokens"], "usd": round(reuse[k + ".usd"], 2),
                   "unpriced_requests": reuse[k + ".unpriced"]} for k in ("tool_only_after_clean_result", "shell_chain_after_clean_exit")},
            "chains_of_2plus": reuse["chains_of_2plus"], "requests_in_chains": reuse["requests_in_chains"], "motifs": motifs},
        "subagents": dict(sub, usd=round(sub["usd"], 2)),
        "latency_s": {"span_total": round(span), "active_total": round(active), "idle_total": round(idle),
                      "model_turn_median": round(med(sorted(lat_model)), 2), "model_turn_p90": round(pct(lat_model, 0.9), 2),
                      "tool_wait_median": round(med(sorted(lat_tool)), 2), "tool_wait_p90": round(pct(lat_tool, 0.9), 2)},
        "work_proxies": dict(work, note="PROXY counts of observed commands; not verified task success"),
        "opportunities_ranked": [{"name": k, **{a: (round(b, 2) if a == "usd" else int(b)) for a, b in v.items()}} for k, v in ranked],
        "price_table_note": "cache prices assumed for: " + ", ".join(sorted(m for m in ASSUMED_CACHE_PRICE_MODELS if m in prices)),
        "ttl_gap_rebuild": {a: (round(b, 2) if a == "usd" else int(b)) for a, b in dict(opp.get("ttl_gap_rebuild", {})).items()},
    }


# ------------------------------------------------------------------ discovery
def _sniff(p: Path) -> str:
    try:
        with _open_regular(p) as f:
            head = f.read(4096)
    except OSError:
        return "claude"
    return "codex" if (b'"session_meta"' in head or b'"ordinal"' in head) else "claude"


def _walk(top: str, budget: Budget) -> list[str]:
    """Regular *.jsonl files below `top`. Links below it are counted and left out: they can lead to files the user did not name."""
    out, todo = [], [top]
    while todo:
        try:
            with os.scandir(todo.pop()) as entries:
                for e in entries:
                    named = (e.name.lower() if os.name == "nt" else e.name).endswith(".jsonl")
                    if not named and not e.is_dir():
                        continue
                    st = os.lstat(e.path)
                    if _is_link(st):
                        budget.links += 1
                    elif stat.S_ISDIR(st.st_mode):
                        todo.append(e.path)
                    elif named and not stat.S_ISREG(st.st_mode):
                        budget.unreadable += 1
                    elif named:
                        if not budget.take("files"):
                            return out
                        out.append(e.path)
        except OSError:
            budget.unreadable += 1
    return out


def discover(paths: list[str], budget: Budget | None = None) -> list[tuple[Path, str, str, str]]:
    out, budget = [], budget or Budget()
    roots = [Path(p).expanduser() for p in paths] or [Path("~/.claude/projects").expanduser(), Path("~/.codex/sessions").expanduser()]
    for root in roots:
        real = os.path.realpath(root)  # a root the user named may itself be a link; names (session, role) come from the path as given
        if root.is_file():
            found = [(root, Path(real))] if budget.take("files") else []
        else:
            found = sorted((root / os.path.relpath(p, real), Path(p)) for p in _walk(real, budget)) if root.exists() else []
        for p, at in found:
            if "subagents" in p.parts:
                out.append((at, "claude", "subagent", p.parent.parent.name))
            else:
                out.append((at, _sniff(at), "main", p.stem))
    return out


def load_all(paths, tags, cache_dir, since, progress=None, budget=None):
    files, cache = [], Path(os.path.realpath(cache_dir)) if cache_dir else None
    budget = budget or Budget()
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
    tagspec = _h(json.dumps(sorted((k, sorted(x.decode("utf8", "replace") for x in v)) for k, v in tags.items())))
    for n, (p, src, role, sess) in enumerate(discover(paths, budget)):
        if budget.full():
            break
        try:
            with _open_regular(p) as f:
                st = os.fstat(f.fileno())
                if since and st.st_mtime < since:
                    continue
                fd = _load_one(f, st, src, role, sess, tags, tagspec, cache / (_h(str(p)) + ".json") if cache else None, budget)
        except OSError:
            budget.unreadable += 1
            continue
        fd["path_id"] = _h(str(p))
        files.append(fd)
        if progress and n % 25 == 0:
            progress(n)
    return files


def _load_one(f, st, src, role, sess, tags, tagspec, ck, budget):
    sig = [st.st_size, int(st.st_mtime), tagspec, SCHEMA]
    if ck:
        try:
            with _open_regular(ck) as cf:
                cached = json.load(cf)
            if cached.get("sig") == sig:
                fd = FileData(cached["fd"])
                if all([budget.take("bytes", fd["bytes"]), budget.take("records", fd.get("records", 0)), budget.take("calls", len(fd["calls"]) + len(fd["tools"]))]):
                    budget.oversized += fd.get("oversized", 0)
                    return fd
        except Exception:
            pass
    fd = parse_file(f, src, role, sess, tags, budget)
    if ck and not budget.full():  # a file read only in part is not cached
        _write_file(ck.parent, ck.name, json.dumps({"sig": sig, "fd": fd}))
    return fd


def _window_files(files, start, end):
    """Keep only calls (and tool uses) with a timestamp in [start, end). Untimed calls are counted, never silently kept."""
    out, untimed = [], 0
    for f in files:
        g = FileData(f)
        calls = []
        for c in f.get("calls") or []:
            t = c.get("t")
            if not t:
                untimed += 1
            elif (start is None or t >= start) and (end is None or t < end):
                calls.append(c)
        if not calls:
            continue
        g["calls"] = calls
        g["tools"] = [u for u in f.get("tools") or [] if u.get("t") and (start is None or u["t"] >= start) and (end is None or u["t"] < end)]
        out.append(g)
    return out, untimed


def coverage(files, start, end):
    """Which UTC days in the window have records, and where the gaps are. Missing days are missing evidence, not zero use."""
    import datetime as dt
    days = sorted({dt.datetime.fromtimestamp(c["t"], dt.timezone.utc).date() for f in files for c in f.get("calls") or [] if c.get("t")})
    if not days:
        return {"days_with_records": 0, "first_record": None, "last_record": None, "window_days": None, "missing_intervals": [],
                "statement": "no records in this window"}
    s = dt.datetime.fromtimestamp(start, dt.timezone.utc).date() if start else days[0]
    e = (dt.datetime.fromtimestamp(end, dt.timezone.utc) - dt.timedelta(seconds=1)).date() if end else days[-1]
    have, gaps, d, gap0 = set(days), [], s, None
    while d <= e:
        if d not in have and gap0 is None:
            gap0 = d
        if d in have and gap0 is not None:
            gaps.append([gap0.isoformat(), (d - dt.timedelta(days=1)).isoformat()])
            gap0 = None
        d += dt.timedelta(days=1)
    if gap0 is not None:
        gaps.append([gap0.isoformat(), e.isoformat()])
    wdays = (e - s).days + 1
    stmt = f"records on {len(days)} of {wdays} days in the window ({days[0]} to {days[-1]})"
    if days[0] > s:
        stmt += f"; nothing before {days[0]}: earlier usage is MISSING, not zero (Claude Code deletes transcripts after about 30 days by default)"
    return {"days_with_records": len(days), "first_record": days[0].isoformat(), "last_record": days[-1].isoformat(), "window_days": wdays,
            "window_start": s.isoformat(), "window_end": e.isoformat(), "missing_intervals": gaps[:50], "missing_interval_count": len(gaps),
            "statement": stmt}


def period_bounds(period=None, start=None, end=None, now=None):
    """(start_ts, end_ts, label) in UTC. period: 24h 7d 30d 90d 6m 12m ytd all; or explicit --from/--to dates (to is inclusive)."""
    import datetime as dt
    now = now or dt.datetime.now(dt.timezone.utc)
    if start or end:
        s = dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc) if start else None
        e = dt.datetime.fromisoformat(end).replace(tzinfo=dt.timezone.utc) + dt.timedelta(days=1) if end else now
        return (s.timestamp() if s else None), e.timestamp(), f"{start or 'start'}..{end or 'now'}"
    if not period or period == "all":
        return None, None, "all available history"
    if period == "ytd":
        return dt.datetime(now.year, 1, 1, tzinfo=dt.timezone.utc).timestamp(), now.timestamp(), f"year to date {now.year}"
    span = {"24h": dt.timedelta(hours=24), "7d": dt.timedelta(days=7), "30d": dt.timedelta(days=30), "90d": dt.timedelta(days=90),
            "6m": dt.timedelta(days=182), "12m": dt.timedelta(days=365)}.get(period)
    if span is None:
        raise ValueError(f"unknown period {period!r}")
    return (now - span).timestamp(), now.timestamp(), f"last {period}"


def run_audit(paths, tag_specs, prices, cache_dir=None, since=None, progress=None, start=None, end=None, limits=None):
    tags = {}
    for spec in tag_specs:
        name, _, needle = spec.partition("=")
        if name and needle:
            tags.setdefault(name, []).append(needle.encode("utf8"))
    budget = Budget(limits)
    files = load_all(paths, tags, cache_dir, since if since is not None else start, progress, budget)  # mtime < start: no record can be in the window
    untimed = 0
    if start is not None or end is not None:
        files, untimed = _window_files(files, start, end)
    by_session: dict = defaultdict(set)              # a tag found in any file of a session applies to the whole session
    for f in files:
        by_session[(f["source"], f["session"])].update(f["tags"])
    for f in files:
        f["tags"] = sorted(by_session[(f["source"], f["session"])])
    res = {"schema": SCHEMA, "overall": analyze(files, prices), "by_tag": {}, "by_source": {}, "coverage": coverage(files, start, end),
           "untimed_calls_excluded": untimed, "input": budget.report()}
    for tg in tags:
        sub_files = [f for f in files if tg in f["tags"]]
        if sub_files:
            res["by_tag"][tg] = analyze([FileData(f) for f in sub_files], prices)
    for src in ("claude", "codex"):
        sub_files = [f for f in files if f["source"] == src]
        if sub_files:
            res["by_source"][src] = analyze([FileData(f) for f in sub_files], prices)
    return res


def anonymize_models(res: dict, prices: dict) -> dict:
    """Replace model ids that have no price entry (private/preview/unknown models) with stable labels, everywhere."""
    names: dict[str, str] = {}

    def label(m):
        if price_for(prices, m) or m == "?":
            return m
        return names.setdefault(m, f"unpriced-model-{len(names) + 1}")

    def fix(a):
        a = dict(a)
        a["by_model"] = {label(m): v for m, v in a["by_model"].items()}
        a["by_role_model"] = [dict(r, model=label(r["model"])) for r in a["by_role_model"]]
        a["unpriced_tokens_by_model"] = {label(m): v for m, v in a["unpriced_tokens_by_model"].items()}
        return a
    out = dict(res)
    out["overall"] = fix(res["overall"])
    out["by_tag"] = {k: fix(v) for k, v in res["by_tag"].items()}
    out["by_source"] = {k: fix(v) for k, v in res["by_source"].items()}
    return out


# ------------------------------------------------------------------ billing join (optional, numeric only)
def spend_log_summary(path: str) -> dict:
    """Cash actually settled by a TaskRail spend ledger: settle rows only (reservations are holds, not charges)."""
    cash, free, n, bad, budget = 0.0, 0.0, 0, 0, Budget()
    with open(path, "rb") as lf:
        for raw in _lines(lf, budget):
            try:
                r = json.loads(raw.decode("utf8", "replace"))
            except Exception:
                bad += 1
                continue
            if not isinstance(r, dict):
                bad += 1
                continue
            if r.get("kind") != "settle":
                continue
            usd, account = r.get("usd"), r.get("account")
            usd = 0 if usd is None else usd
            if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not 0 <= usd <= MAX_ROW_USD or not isinstance(account, (str, type(None))):
                bad += 1  # also NaN and infinity
                continue
            n += 1
            if account == "free":
                free += usd
            else:
                cash += usd
    return {"settle_rows": n, "cash_usd": round(cash, 2), "free_allocation_list_usd": round(free, 2), "unparseable_lines": bad + budget.oversized,
            "partial": bool(budget.hit)}


# ------------------------------------------------------------------ writing the report
class OutputRefused(OSError):
    """The output folder or a report file is a link or not a plain file. Nothing was written through it."""


def _check_out(out: Path) -> None:
    """Refuse a linked output folder or report file. A relative folder is checked from the current directory down, because a checkout can
    hold those entries; for an absolute one the folders above it are the user's own choice."""
    for p in ([out] if out.is_absolute() else [q for q in [out, *out.parents] if q.parts]) + [out / "audit.json", out / "audit.md"]:
        try:
            st = os.lstat(p)
        except (FileNotFoundError, NotADirectoryError):
            continue
        report = p.parent == out and p != out
        if _is_link(st) or not (stat.S_ISREG if report else stat.S_ISDIR)(st.st_mode):
            raise OutputRefused(f"{p} is a link or not a plain {'file' if report else 'folder'}; nothing was written there. Remove it or choose another folder with --out.")


def _open_folder(out: Path) -> int:
    """POSIX: create the folder and return a descriptor for it, one step at a time and without following a link in a checked step."""
    if out.is_absolute():
        out.parent.mkdir(parents=True, exist_ok=True)
        at, steps = str(out.parent), [out.name] if out.name else []
    else:
        at, steps = ".", list(out.parts)
    fd = os.open(at, os.O_RDONLY | os.O_DIRECTORY)
    for step in steps:
        try:
            try:
                os.mkdir(step, dir_fd=fd)
            except FileExistsError:
                pass
            nxt = os.open(step, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        finally:
            os.close(fd)
        fd = nxt
    return fd


def _write_file(folder: Path, name: str, text: str, dir_fd: int | None = None) -> None:
    """Write a new file and move it over `name`: an existing link there is replaced, never followed."""
    at = (lambda n: n) if dir_fd is not None else (lambda n: str(folder / n))
    tmp = f".{name}.{secrets.token_hex(8)}.tmp"
    fd = os.open(at(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o666, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            f.write(text)
        os.replace(at(tmp), at(name), src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        os.unlink(at(tmp), dir_fd=dir_fd)
        raise


def write_reports(out: Path, texts: dict[str, str]) -> None:
    _check_out(out)
    if os.name == "nt":  # no folder descriptors: check again after creating it
        out.mkdir(parents=True, exist_ok=True)
        _check_out(out)
        for name, text in texts.items():
            _write_file(out, name, text)
        return
    try:
        fd = _open_folder(out)
    except OSError as e:
        raise OutputRefused(f"cannot open the output folder {out} without following a link: {e.strerror}. Choose another folder with --out.") from e
    try:
        for name, text in texts.items():
            _write_file(out, name, text, fd)
    finally:
        os.close(fd)


# ------------------------------------------------------------------ rendering
def _n(x):
    return f"{int(x):,}"


def input_warnings(i: dict | None) -> list[str]:
    """Plain sentences about input that was left out."""
    if not i:
        return []
    out = []
    if i["limits_reached"]:
        out.append("PARTIAL COVERAGE: reading stopped at a limit (" + ", ".join(f"{k} {_n(v)}" for k, v in i["limits_reached"].items())
                   + "). Every total below is too low. Raise it with --limit NAME=N or audit fewer paths.")
    if i["unreadable_skipped"]:
        out.append(f"PARTIAL COVERAGE: {_n(i['unreadable_skipped'])} files or folders could not be read as regular files and were skipped.")
    if i["links_skipped"]:
        out.append(f"{_n(i['links_skipped'])} links below the audited folders were not followed. Name a linked folder itself to audit it.")
    if i["oversized_records_skipped"]:
        out.append(f"{_n(i['oversized_records_skipped'])} records over {_n(MAX_LINE_BYTES)} bytes were skipped.")
    return out


def render_md(res: dict, billing: str, spend: dict | None, title="TaskRail context-efficiency audit") -> str:
    o = res["overall"]
    t, s, c, ca, tl, sb, lt, op = o["tokens"], o["scope"], o["context"], o["cache"], o["tools"], o["subagents"], o["latency_s"], o["opportunities_ranked"]
    L = [f"# {title}", "",
         "Generated locally by `taskrail audit`. No network, no credentials, no model calls. Contains numbers and tool/model names only: no prompts, code, paths or outputs.", "",
         *([*(f"- {w}" for w in input_warnings(res.get("input"))), ""] if input_warnings(res.get("input")) else []),
         *(["## Window and coverage", f"- Window: {res['window']['label']} (UTC). Evidence: {res['coverage']['statement']}.",
            f"- Missing intervals inside the window: {res['coverage'].get('missing_interval_count', 0)} (missing evidence, never counted as zero use).",
            *( [f"- Previous equal window: {_n(res['compare_previous']['previous_tokens'])} tokens vs {_n(res['compare_previous']['current_tokens'])} now; "
                f"previous coverage: {res['compare_previous']['previous_coverage']['statement']}."
                + (" The previous window was read only in PART." if res['compare_previous'].get('previous_input', {}).get('partial') else "")] if res.get('compare_previous') else []), ""]
           if res.get("window") and res.get("coverage") else []),
         "## Scope and deduplication",
         f"- Files: {_n(s['files'])} ({_n(s['bytes_read'])} bytes), sessions: {_n(s['sessions'])}, model calls after dedup: {_n(s['calls_after_dedup'])}",
         f"- Duplicate records dropped: {_n(s['duplicate_records_within_files'])} inside files (streamed blocks of one message), {_n(s['duplicate_calls_across_files'])} across files (resumed or forked sessions)",
         f"- Assistant records without usage telemetry: {_n(s['records_without_usage'])}", "",
         "## Tokens",
         "| fresh input | cache write | cache read | output | total processed | cache-read share of input |", "|---|---|---|---|---|---|",
         f"| {_n(t['fresh_input'])} | {_n(t['cache_write'])} | {_n(t['cache_read'])} | {_n(t['output'])} | {_n(t['total_processed'])} | {t['cache_read_share_of_input']:.1%} |", "",
         "Cache reads are the cheap, intended path. They are not counted as waste. Only the operations below are analysed as avoidable.", "",
         "## Cost",
         f"- API-equivalent at list prices: **${o['api_equivalent_usd']:,.2f}** (assumed price table; cache-write prices are assumptions; see method)",
         "- API-equivalent by token type (priced models): " + ", ".join(f"{k.replace('_', ' ')} ${v:,.2f}" for k, v in o["api_equivalent_usd_by_token_type"].items()),
         "- Billed cash: " + ("not observable from transcripts (billing mode `%s`)." % billing) +
         (f" TaskRail ledger settled cash (a different population: only calls routed through TaskRail; not comparable with the API-equivalent figure): ${spend['cash_usd']:,.2f} over {spend['settle_rows']} rows (settle rows only), free-allocation list value ${spend['free_allocation_list_usd']:,.2f}."
          + (f" {_n(spend['unparseable_lines'])} malformed rows were skipped." if spend.get("unparseable_lines") else "")
          + (" The ledger was read only in PART (size limit)." if spend.get("partial") else "") if spend else ""),
         ] + ([f"- Unpriced models (excluded from $): {json.dumps(o['unpriced_tokens_by_model'])}"] if o["unpriced_tokens_by_model"] else []) + [
         "", "## Context", f"- First-call (fixed) context, median: main {_n(c['first_call_context_median_main'])} tokens, subagent {_n(c['first_call_context_median_subagent'])} tokens",
         f"- Context growth per call: median {_n(c['growth_per_call_median'])}, p90 {_n(c['growth_per_call_p90'])} tokens; compactions/resets detected: {_n(c['compactions_or_resets'])}",
         f"- Fixed-prefix re-reads: {_n(c['fixed_prefix_read_tokens'])} tokens = {c['fixed_prefix_share_of_cache_read']:.1%} of cache reads (cost of carrying the prefix; not waste); about ${c['fixed_prefix_read_usd_priced']:,.2f} of API-equivalent cache-read cost on priced models", "",
         "## Cache rebuilds",
         f"- Cache write tokens in files using a 1-hour TTL: {_n(ca.get('write_tokens_under_1h_ttl_files', 0))}; 5-minute or unspecified: {_n(ca.get('write_tokens_under_5m_default_files', 0))}. Rebuilds are judged against the TTL in force for each file.",
         f"- Early invalidation (prefix lost while the TTL was still live): {_n(ca.get('early_invalidation_events', 0))} events, {_n(ca.get('early_invalidation_tokens', 0))} tokens rewritten (actionable)",
         f"- After an idle gap longer than the TTL: {_n(ca.get('ttl_gap_events', 0))} events, {_n(ca.get('ttl_gap_tokens', 0))} tokens (follows from the idle time between prompts, not from tool behavior); extra cost vs a cache hit on priced models: ${o['ttl_gap_rebuild'].get('usd', 0):,.2f}",
         f"- Share of all cache-write tokens that rebuilt a prefix already written once (idle gap or early loss): {ca.get('rebuild_share_of_cache_writes', 0):.1%}",
         f"- Compaction/reset events: {_n(ca.get('compaction_events', 0))}", "",
         "## Tool calls",
         f"- Calls: {_n(tl['calls'])}; top: " + ", ".join(f"{n} {_n(k)}" for n, k in tl["top"]),
         "- Repeats whose result was byte-identical to the previous result of the same call: top " + (", ".join(f"{n} {_n(k)}" for n, k in tl["redundant_unchanged_top"]) or "none"),
         f"- Oversized results (>= {BIG_RESULT_TOK:,} est. tokens): {_n(tl['oversized_results'])}", "",
         "## Subagents",
         f"- Subagent files: {_n(sb['files'])}, calls: {_n(sb['calls'])}, tokens processed {_n(sb['tokens'])} ({sb['tokens'] / max(1, t['total_processed']):.1%} of all), API-equivalent ${sb['usd']:,.2f} on priced models, summed first-call context: {_n(sb['fixed_overhead_tokens'])} tokens",
         f"- Small delegations (<=3 calls, >100k tokens processed): {_n(sb['small'])} ({_n(sb['small_tokens'])} tokens)",
         f"- Tool calls repeated across agents with identical results: {_n(sb['cross_dup'])} (~{_n(sb['cross_dup_tok'])} est. tokens)", "",
         "## Latency",
         f"- Span {_n(lt['span_total'])}s, active {_n(lt['active_total'])}s, idle gaps {_n(lt['idle_total'])}s. Model turn median {lt['model_turn_median']}s (p90 {lt['model_turn_p90']}s); tool wait median {lt['tool_wait_median']}s (p90 {lt['tool_wait_p90']}s)", "",
         "## Observed work (PROXY, not verified success)",
         f"- Edit calls {_n(o['work_proxies'].get('edit_calls', 0))}, commits {_n(o['work_proxies'].get('commits', 0))}, test runs {_n(o['work_proxies'].get('test_runs', 0))}", "",
         "## Largest actionable opportunities (MODELED, upper bound, not measured savings)",
         f"$ covers priced models only ({o['priced_share_of_tokens']:.1%} of tokens are priced); events and tokens cover every model.", "",
         "| rank | opportunity | events | token-reads avoidable (all models) | modeled API-equiv $ (priced models) | events unpriced |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(op[:3], 1):
        L.append(f"| {i} | {r['name']} | {_n(r.get('events', 0))} | {_n(r.get('tokens', 0))} | ${r.get('usd', 0):,.2f} | {_n(r.get('unpriced_events', 0))} |")
    L += ["", "Models: `oversized_results_capped_2k` = carry-forward cost removed if every tool result over 8k est. tokens were bounded to 2k; "
          "`redundant_unchanged_calls` = carry-forward plus the round trip of a repeat call whose result was identical; "
          "`early_cache_invalidation` = rewritten prefix priced as cache read instead of write. Each assumes the model would otherwise behave identically.", ""]
    dr = o["decision_reuse_headroom"]
    a, b = dr["tool_only_after_clean_result"], dr["shell_chain_after_clean_exit"]
    L += ["## Decision-reuse headroom (CEILING, Claude transcripts only)",
          f"- Requests that emitted only tool calls right after a clean tool result: {_n(a['requests'])} of {_n(dr['tool_requests'])} tool-using requests ({a['requests'] / max(1, dr['tool_requests']):.1%}); {_n(a['tokens'])} tokens, ${a['usd']:,.2f} API-equivalent on priced models.",
          f"- Narrow case, shell command after a clean shell command: {_n(b['requests'])} requests, ${b['usd']:,.2f}. Runs of 2+ such requests in a row: {_n(dr['chains_of_2plus'])}.",
          *([f"- Recurring structure (shell chains): {m['literal_pair_recurs_in_2plus_sessions']['share']:.1%} of those requests repeat a literal command pair seen in 2+ sessions "
             f"(${m['literal_pair_recurs_in_2plus_sessions']['usd']:,.2f}); {m['shape_predictable_out_of_sample']['share']:.1%} match the most common successor shape out of sample (${m['shape_predictable_out_of_sample']['usd']:,.2f}). "
             f"Top shape pairs: " + ", ".join(f"{x['from']} then {x['to']} ({_n(x['count'])})" for x in m['top_shape_bigrams'][:5])]
            if (m := dr.get("motifs")) and m.get("candidates") else []),
          "- This bounds what guarded decision reuse (HarnessMM-style) could address. A log cannot show whether the next action was knowable one step earlier, so it is NOT a saving estimate and overlaps the opportunities above.", ""]
    L += ["## Cost by role and model (top rows; $ on priced models)", "| role | model | calls | tokens | API-equiv $ |", "|---|---|---|---|---|"]
    for r in o["by_role_model"][:6]:
        L.append(f"| {r['role']} | {r['model']} | {_n(r['calls'])} | {_n(r['tokens'])} | ${r['api_equivalent_usd']:,.2f} |")
    L += [""]
    L += ["## Largest sessions (ids are hashes)", "| session | source | calls | total tokens | API-equiv $ |", "|---|---|---|---|---|"]
    for r in o["top_sessions"][:5]:
        L.append(f"| {r['session']} | {r['source']} | {_n(r['calls'])} | {_n(r['tokens'])} | ${r['api_equivalent_usd']:,.2f} |")
    L += ["", f"Sessions at or above 100M tokens: {o['sessions_over_100M_tokens']}. Fixed-prefix sensitivity: every 10,000 tokens removed from the always-present prefix is worth about ${o['prefix_sensitivity_usd_per_10k_tokens']:,.2f} of cache reads across priced calls (MODELED, excludes first-write cost).", ""]
    if res["by_tag"]:
        L += ["## By tag (sessions can carry several tags; rows overlap)", "| tag | sessions | calls | total tokens | API-equiv $ |", "|---|---|---|---|---|"]
        for k, v in res["by_tag"].items():
            L.append(f"| {k} | {_n(v['scope']['sessions'])} | {_n(v['scope']['calls_after_dedup'])} | {_n(v['tokens']['total_processed'])} | ${v['api_equivalent_usd']:,.2f} |")
        L.append("")
    if res["by_source"]:
        L += ["## By source", "| source | sessions | calls | total tokens | API-equiv $ |", "|---|---|---|---|---|"]
        for k, v in res["by_source"].items():
            L.append(f"| {k} | {_n(v['scope']['sessions'])} | {_n(v['scope']['calls_after_dedup'])} | {_n(v['tokens']['total_processed'])} | ${v['api_equivalent_usd']:,.2f} |")
        L.append("")
    L += ["## Limits", "See docs/research/AUDIT_METHOD.md. Short version: token counts come from provider usage fields; tool-result tokens are estimated from length; "
          "billing is not in transcripts; success is not observable without an independent check; modeled figures are not measured savings."]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    boundary.printable_output()
    ap = argparse.ArgumentParser(prog="taskrail-audit", description="Local context-efficiency audit of Claude Code / Codex transcripts. Read-only; no network.")
    ap.add_argument("paths", nargs="*", help="transcript files or directories (default: ~/.claude/projects and ~/.codex/sessions)")
    ap.add_argument("--out", default="taskrail-audit", help="output directory for audit.md and audit.json")
    ap.add_argument("--prices", help="JSON of per-1M prices ({model:{in,out,cached|cache_read,cache_write}}, or a router.json)")
    ap.add_argument("--billing", choices=["subscription", "api", "unknown"], default="unknown")
    ap.add_argument("--spend-log", help="optional TaskRail spend ledger for settled cash (numeric aggregate only)")
    ap.add_argument("--tag", action="append", default=[], metavar="NAME=TEXT", help="tag sessions whose raw bytes contain TEXT; repeat a NAME to OR several texts (only NAME is reported)")
    ap.add_argument("--since", help="only files modified on/after YYYY-MM-DD")
    ap.add_argument("--cache", help="directory for per-file numeric parse cache (incremental re-runs)")
    ap.add_argument("--anonymize-models", action="store_true", help="relabel models without a price entry (private/preview ids) in the report")
    ap.add_argument("--raw", action="store_true", help="do not redact the report (private use only)")
    ap.add_argument("--title", default="TaskRail context-efficiency audit")
    ap.add_argument("--period", choices=["24h", "7d", "30d", "90d", "6m", "12m", "ytd", "all"], help="time window by record timestamp (UTC)")
    ap.add_argument("--from", dest="date_from", help="window start YYYY-MM-DD (UTC, inclusive)")
    ap.add_argument("--to", dest="date_to", help="window end YYYY-MM-DD (UTC, inclusive)")
    ap.add_argument("--compare", choices=["previous"], help="also audit the equally long window just before, and report the change")
    ap.add_argument("--json", action="store_true", help="print the JSON result to stdout as well")
    ap.add_argument("--limit", action="append", default=[], metavar="NAME=N", help="stop reading at this total and report partial coverage; NAME: " + ", ".join(f"{k} ({v:,})" for k, v in LIMITS.items()))
    a = ap.parse_args(argv)
    limits = {}
    for spec in a.limit:
        name, _, num = spec.partition("=")
        if name not in LIMITS or not re.fullmatch(r"[0-9]{1,18}", num):
            ap.error(f"--limit takes NAME=N with NAME one of {', '.join(LIMITS)}")
        limits[name] = int(num)
    out = Path(a.out)
    try:
        _check_out(out)  # before the long part; write_reports checks again
    except OutputRefused as e:
        print(f"taskrail-audit: {e}", file=sys.stderr)
        return 2
    since = None
    if a.since:
        import datetime as dt
        since = dt.datetime.fromisoformat(a.since).timestamp()
    start, end, label = period_bounds(a.period, a.date_from, a.date_to)
    t0 = time.time()
    res = run_audit(a.paths, a.tag, load_prices(a.prices), a.cache, since,
                    progress=lambda n: print(f"  parsed {n} files...", file=sys.stderr), start=start, end=end, limits=limits)
    res["window"] = {"label": label, "start_utc": start, "end_utc": end, "timezone": "UTC"}
    if a.compare and start is not None and end is not None:
        prev = run_audit(a.paths, a.tag, load_prices(a.prices), a.cache, None, start=start - (end - start), end=start, limits=limits)
        cur_t, prev_t = res["overall"]["tokens"]["total_processed"], prev["overall"]["tokens"]["total_processed"]
        res["compare_previous"] = {"previous_tokens": prev_t, "current_tokens": cur_t, "previous_api_equivalent_usd": prev["overall"].get("api_equivalent_usd"),
                                   "current_api_equivalent_usd": res["overall"].get("api_equivalent_usd"), "previous_coverage": prev["coverage"], "previous_input": prev["input"],
                                   "note": "a change is only meaningful where both windows have comparable coverage"}
    if a.anonymize_models:
        res = anonymize_models(res, load_prices(a.prices))
    spend = spend_log_summary(a.spend_log) if a.spend_log else None
    res["billing_mode"] = a.billing
    res["spend_log"] = spend
    res["observer_seconds"] = round(time.time() - t0, 1)
    title = a.title
    if a.raw:
        print(redact.RAW_WARNING, file=sys.stderr)
    else:  # names the user or a tool chose (tags, title, tool and model names) can carry private text
        res, title = redact.redact(res), redact.redact_text(title)
    res["redaction"] = {"redacted": not a.raw, "notice": redact.RAW_WARNING if a.raw else redact.NOTICE}
    try:
        write_reports(out, {"audit.json": json.dumps(res, indent=1, sort_keys=True),
                            "audit.md": render_md(res, a.billing, spend, title) + f"\n## Redaction\n{res['redaction']['notice']}\n"})
    except OutputRefused as e:
        print(f"taskrail-audit: {e}", file=sys.stderr)
        return 2
    for w in input_warnings(res["input"]):
        print(f"taskrail-audit: {w}", file=sys.stderr)
    if a.json:
        print(json.dumps(res, sort_keys=True))
    else:
        print(f"{label}: {res['coverage']['statement']}")
    print(f"wrote {out / 'audit.md'} and {out / 'audit.json'} ({res['observer_seconds']}s)", file=sys.stderr if a.json else sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
